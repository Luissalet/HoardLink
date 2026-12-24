"""Shortcuts (facet ``shortcuts``): when this happens, with these things, do this and this, and leave it or propose it.

One list for everything that runs on its own: the shortcuts kept here (``<data>/shortcuts.db``), the rules
(:mod:`rules`), the scheduled jobs (:mod:`jobs`) and the compiled procedures of Faustus, which run where they always did. A
rule or a job is read as a shortcut and written back where it lives, with everything it had; when it is given something a rule
cannot say (a conversion, a condition on a text, a proposal) it becomes a shortcut, and :meth:`ShortcutsFacet.put_back` puts the
original back.

What starts one: a thing of an app that is new or has changed (what :mod:`materials` hears), an event of the bus, a time, or
the person with a button: in the page, in Ctrl K of any app, on the front page or on the phone (``/s/<id>``). The steps come
from what the apps declare they take and give (:mod:`materials_graph`); nothing here is written for an app.

:mod:`shortcuts_model` has the document and its sentences, :mod:`shortcuts_run` runs it, :mod:`shortcuts_look` shows what it
would do and what it would have done, :mod:`shortcuts_words` writes one from a sentence, :mod:`shortcuts_gallery` ten to start.

It keeps itself in check: a shortcut does not start from what it made itself, nor go round in a ring with others; what comes in
all at once waits for a yes; the same failure three times in a row makes it rest, longer each time, and it says so once.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import queue
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Optional
from urllib.parse import quote

from .. import fam_materials as fm
from . import jobs
from .rules import example_rules
from .facets import Facet, Reply, Request, deny_anonymous
from .shortcuts_gallery import GALLERY
from .shortcuts_look import Looker, iso_of, ts_of
from .shortcuts_model import PLACES, Words, both, from_job, from_rule, month_due, month_times, new_id, once_at, problems, tidy, to_job, to_rule
from .shortcuts_run import PAUSE_AFTER, PAUSES_S, Runner, Store, view_of
from .shortcuts_words import Reader

logger = logging.getLogger("hoard_hub.shortcuts")

ROUTE = "/api/shortcuts"
SETTLE_S = {"new": 12.0, "changed": 90.0}      # a thing that is still being made keeps changing: wait until it stops
BURST, BURST_WINDOW_S = 12, 600.0              # more than these at once wait for a yes
MAX_CHAIN = 4                                  # shortcuts started by what others made
PROCEDURES_S = 60.0
BY_PERSON = ("person", "agent")
_SKIP = ("trace.", "hub.call", "agent.call", "hub.rule.", "shortcut.", "agora.usage.", "agora.agent.", "web.", "hub.link.")
_PAGE = Path(__file__).resolve().parent / "ui" / "shortcut_page.html"
_GONE = {"ok": False, "status": 404, "error": "Ese atajo ya no está / that shortcut is gone"}


class ShortcutsFacet(Facet):
    id = "shortcuts"
    ui_scripts = ("shortcuts.js",)
    ui_deferred_tab = ("shortcuts", "Atajos", "Shortcuts", 10)

    def __init__(self, hub: Any):
        super().__init__(hub)
        self.store = Store(os.path.join(hub.config.data_dir, "shortcuts.db"))
        self._lock = threading.RLock()
        self.runner = Runner(self)
        self.look = Looker(self)
        self.reader = Reader(self)
        self._queue: "queue.Queue[tuple[str, Any]]" = queue.Queue()
        self._offs: list[Any] = []
        self._thread: Optional[threading.Thread] = None
        self._closing = threading.Event()
        self._version = int(time.time())
        self._words: Optional[tuple[Any, float, Words]] = None
        self._last_fire: dict[str, float] = {}
        self._asked_procedures = 0.0

    # -- life ------------------------------------------------------------------------------------------------------------------
    def start(self) -> None:
        materials = self.hub.facet("materials")
        if materials is not None:
            if not self.store.rows("SELECT 1 FROM meta WHERE key='since'"):
                now = time.time()                                    # what is already there is not new
                self.store.many("INSERT OR IGNORE INTO seen(uri, revision, ts) VALUES(?,?,?)", [(r["uri"], r["revision"], now) for r in materials.all_rows()])
                self.store.write("INSERT OR REPLACE INTO meta(key, value) VALUES('since', ?)", (str(now),))
            self._offs.append(materials.on_change(lambda rows: self._queue.put(("things", rows))))
        self._offs.append(self.hub.events.subscribe(self._heard))
        if not getattr(self.hub.config, "isolated", False) and getattr(self.hub.config, "jobs_enabled", True):
            self.runner.start()
            self._thread = threading.Thread(target=self._loop, name="shortcuts-watch", daemon=True)
            self._thread.start()

    def close(self) -> None:
        self._closing.set()
        for off in self._offs:
            try:
                off()
            except Exception:  # noqa: BLE001
                pass
        self._queue.put(("close", None))
        self.runner.close()
        if self._thread is not None:
            self._thread.join(timeout=3.0)
        self.store.close()

    def manifests_changed(self, _app_ids: list[str]) -> None:
        self._words = None
        self.changed()

    # -- names --------------------------------------------------------------------------------------------------------------------
    def lang(self) -> str:
        materials = self.hub.facet("materials")
        return materials.runner.lang({}) if materials else "es"

    def modes(self) -> list[dict[str, Any]]:
        modes = self.hub.facet("modes")
        try:
            return [{"id": m["id"], "name": both(m.get("name"))} for m in modes.list()] if modes else []
        except Exception:  # noqa: BLE001
            return []

    def projects(self) -> dict[str, str]:
        desk = self.hub.facet("desk")
        try:
            rows = desk.desk().get("projects") if desk else []
            return {str(p["id"]): str(p.get("title") or p["id"]) for p in rows or [] if isinstance(p, dict) and p.get("id")}
        except Exception:  # noqa: BLE001
            return {}

    def words(self) -> Words:
        materials = self.hub.facet("materials")
        registry = materials.registry() if materials else _Nothing()
        kept = self._words
        if kept is None or (materials and kept[0] is not registry) or time.monotonic() - kept[1] > 20:
            kept = self._words = (registry, time.monotonic(), Words(registry, {"modes": {m["id"]: m["name"] for m in self.modes()}, "projects": self.projects(), "titles": _Titles(self), "apps": {a.id: a.name for a in self.hub.apps}}))
        return kept[2]

    def row(self, uri: Any) -> Optional[dict[str, Any]]:
        """A thing as what is in hand, from what the Hub keeps."""
        materials, ref = self.hub.facet("materials"), fm.parse_uri(uri)
        if materials is None or ref is None:
            return None
        kept = materials._kept(ref) or materials.look(ref.uri)
        return Looker._row(kept) if kept else None

    def pick(self, spec: dict[str, Any]) -> list[dict[str, Any]]:
        return self.look.rows(spec, limit=int(spec.get("limit") or 10))

    def faustus(self, method: str, path: str, body: Any = None, timeout: float = 30.0) -> dict[str, Any]:
        """A route of Faustus, wherever it runs: ``{ok: False, error}`` when it does not answer."""
        from . import night as there
        night, base = self.hub.facet("night"), there._url(self.hub)
        if night is None or not base:
            return {"ok": False, "status": 503, "error": there.AWAY}
        request = urllib.request.Request(base + path, method=method, headers={"Authorization": "Bearer " + self.hub.token, "Accept": "application/json", "Content-Type": "application/json"},
                                         data=json.dumps(body or {}, ensure_ascii=False).encode("utf-8") if method == "POST" else None)
        try:
            with night._opener.open(request, timeout=timeout) as answer:
                data = json.loads(answer.read().decode("utf-8"))
                return data if isinstance(data, dict) else {"ok": True, "items": data}
        except urllib.error.HTTPError as exc:
            with exc:
                try:
                    said = json.loads(exc.read().decode("utf-8"))
                except ValueError:
                    said = {}
            detail = said.get("detail") or said.get("error") if isinstance(said, dict) else ""
            return {"ok": False, "status": exc.code, "error": str(detail or f"Faustus: HTTP {exc.code}")[:400]}
        except (OSError, ValueError):
            return {"ok": False, "status": 503, "error": there.AWAY}

    # -- the documents ---------------------------------------------------------------------------------------------------------------
    def changed(self) -> None:
        self._version += 1

    def _docs(self) -> list[dict[str, Any]]:
        return [json.loads(r[0]) for r in self.store.rows("SELECT body FROM docs ORDER BY n, id")]

    def _put(self, doc: dict[str, Any]) -> None:
        with self._lock:
            n = self.store.rows("SELECT n FROM docs WHERE id=?", (doc["id"],))
            place = n[0][0] if n else self.store.rows("SELECT coalesce(max(n),0)+1 FROM docs")[0][0]
            self.store.write("INSERT OR REPLACE INTO docs(id, body, n) VALUES(?,?,?)", (doc["id"], json.dumps(doc, ensure_ascii=False, default=str), place))
        self.changed()

    def _touch(self, doc_id: str, fn: Any) -> Optional[dict[str, Any]]:
        """Change a kept document as it is now (runs and the person write to it at the same time)."""
        with self._lock:
            found = self.store.rows("SELECT body FROM docs WHERE id=?", (doc_id,))
            if not found:
                return None
            doc = json.loads(found[0][0])
            fn(doc)
            self.store.write("UPDATE docs SET body=? WHERE id=?", (json.dumps(doc, ensure_ascii=False, default=str), doc_id))
        self.changed()
        return doc

    def places(self) -> dict[str, list[str]]:
        return {r[0]: json.loads(r[1]) for r in self.store.rows("SELECT id, places FROM places")}

    def get_doc(self, doc_id: Any) -> Optional[dict[str, Any]]:
        """A shortcut, a rule or a job as a document, with ``store`` saying where it lives. A name is accepted too."""
        doc_id = str(doc_id or "").strip()
        found = self.store.rows("SELECT body FROM docs WHERE id=?", (doc_id,))
        if found:
            return {**json.loads(found[0][0]), "store": "shortcuts"}
        rule = self.hub.rules.get(doc_id)
        if rule is not None:
            return {**from_rule(rule), "places": self.places().get(doc_id, [])}
        job = self.hub.jobs.get(doc_id)
        if job is not None:
            return {**from_job(job), "places": self.places().get(doc_id, [])}
        wanted = fm._fold(doc_id)
        if len(wanted) < 3:
            return None
        named = [(d, [fm._fold(n) for n in both(d["name"]).values()]) for d in self.everything()]
        return next((d for d, names in named if wanted in names), None) or next((d for d, names in named if any(wanted in n for n in names)), None)

    def everything(self) -> list[dict[str, Any]]:
        places = self.places()
        return [{**d, "store": "shortcuts"} for d in self._docs()] + [{**from_rule(r), "places": places.get(r["id"], [])} for r in self.hub.rules.list()] \
            + [{**from_job(j), "places": places.get(j["id"], [])} for j in self.hub.jobs.list()]

    def last_run(self, doc_id: Any) -> float:
        found = self.store.rows("SELECT body FROM docs WHERE id=?", (str(doc_id or ""),))
        return float(json.loads(found[0][0]).get("last_run_ts") or 0) if found else 0.0

    def watching_since(self) -> float:
        found = self.store.rows("SELECT value FROM meta WHERE key='since'")
        return float(found[0][0]) if found else time.time()

    def wrong(self, doc: dict[str, Any]) -> list[dict[str, Any]]:
        checked = self.look.check_make(doc) if self.hub.facet("materials") else {}
        return problems(doc, make=lambda step: checked.get(step["id"]))

    def save(self, raw: Any) -> dict[str, Any]:
        """Keep a shortcut, new or not. Switched on, it has to be able to run; off, it can be half done."""
        doc = tidy(raw)
        doc_id = str(doc.get("id") or "")
        if doc_id.startswith("g-"):
            doc_id = ""
        for step in doc["steps"]:
            step.pop("by", None)
        wrong = self.wrong(doc)
        if doc["on"] and wrong:
            return {"ok": False, "status": 422, "error": wrong[0]["es"] + " / " + wrong[0]["en"], "problems": wrong}
        if not both(doc["name"])["es"].strip():
            doc["name"] = self.reader._name(doc, self.lang())
        rule, job = self.hub.rules.get(doc_id) if doc_id else None, self.hub.jobs.get(doc_id) if doc_id else None
        if rule is not None or job is not None:
            return self._save_there(doc_id, doc, rule, job, wrong)
        now = time.time()
        with self._lock:
            found = self.store.rows("SELECT body FROM docs WHERE id=?", (doc_id,))
            before = json.loads(found[0][0]) if found else None
            keep = {k: before[k] for k in ("created_ts", "runs", "last", "last_run_ts", "on_since", "came_from", "fails") if before and k in before}
            doc_id = doc_id or new_id(d["id"] for d in self._docs())
            doc = {**{k: v for k, v in doc.items() if k not in ("store", "missing", "id")}, "id": doc_id, "created_ts": now, "runs": 0, "last": None, **keep, "updated_ts": now}
            if doc["on"] and (not before or not before.get("on") or before.get("when") != doc["when"]):
                doc["on_since"] = now
                if doc["when"].get("every"):
                    doc["last_run_ts"] = now
                doc.pop("fails", None)
            self._put(doc)
        return {"ok": True, "shortcut": self.view(self.get_doc(doc_id)), "problems": wrong}

    def _save_there(self, doc_id: str, doc: dict[str, Any], rule: Optional[dict[str, Any]], job: Optional[dict[str, Any]], wrong: list[dict[str, Any]]) -> dict[str, Any]:
        """A rule or a job goes back to its place when it can still say it; else it moves here with its count and its past."""
        before = rule or job
        patch = to_rule(doc, before) if rule is not None else to_job(doc, before)
        if patch is not None:
            res = self.hub.rules.update(doc_id, patch) if rule is not None else self.hub.jobs.update(doc_id, patch)
            if not res.get("ok"):
                return {"ok": False, "status": 422, "error": res.get("error"), "problems": wrong}
            self.store.write("INSERT OR REPLACE INTO places(id, places) VALUES(?,?)", (doc_id, json.dumps(doc["places"])))
            self.changed()
            return {"ok": True, "shortcut": self.view(self.get_doc(doc_id)), "problems": wrong}
        now = time.time()
        store = "rules" if rule is not None else "jobs"
        moved = {**{k: v for k, v in doc.items() if k not in ("store", "id")}, "id": new_id(d["id"] for d in self._docs()), "created_ts": before.get("created_ts") or now, "runs": int(before.get("runs") or 0),
                 "last": before.get("last"), "last_run_ts": before.get("last_run_ts"), "updated_ts": now, "came_from": {"store": store, "doc": before}}
        if doc["on"]:
            moved["on_since"] = now
        self._put(moved)
        (self.hub.rules if rule is not None else self.hub.jobs).remove(doc_id)
        self.store.write("DELETE FROM places WHERE id=?", (doc_id,))
        return {"ok": True, "shortcut": self.view(self.get_doc(moved["id"])), "problems": wrong, "moved": True}

    def _add_there(self, store: str, old: dict[str, Any]) -> dict[str, Any]:
        """A rule or a job back in its place, with its count and its past."""
        engine = self.hub.rules if store == "rules" else self.hub.jobs
        res = engine.add({k: v for k, v in old.items() if k not in ("runs", "last", "next_run_ts", "running")})
        if not res.get("ok"):
            return {"ok": False, "status": 409, "error": res.get("error")}
        with engine._lock:
            for row in getattr(engine, store):
                if row["id"] == old["id"]:
                    row.update({k: v for k, v in old.items() if k not in ("next_run_ts", "running")})
            engine._save()
        self.changed()
        return {"ok": True, "shortcut": self.view(self.get_doc(old["id"]))}

    def put_back(self, doc_id: str) -> dict[str, Any]:
        """The rule or the job a shortcut was, as it was."""
        doc = self.get_doc(doc_id)
        was = (doc or {}).get("came_from")
        if not was:
            return {"ok": False, "status": 409, "error": "Eso no era una regla / that was not a rule"}
        res = self._add_there(was["store"], was["doc"])
        if res.get("ok"):
            self.store.write("DELETE FROM docs WHERE id=?", (doc["id"],))
        return res

    def switch(self, doc_id: str, on: bool) -> dict[str, Any]:
        doc = self.get_doc(doc_id)
        if doc is None:
            return dict(_GONE)
        if doc["store"] != "shortcuts" and not on:                       # a rule is switched off even when it has something wrong
            return self._save_there(doc["id"], {**doc, "on": False}, self.hub.rules.get(doc["id"]), self.hub.jobs.get(doc["id"]), [])
        return self.save({**doc, "on": on})

    def remove(self, doc_id: str) -> dict[str, Any]:
        """Take one off. The answer carries it whole, so the page can put it back."""
        doc = self.get_doc(doc_id)
        if doc is None:
            return dict(_GONE)
        original = {k: v for k, v in doc.items() if k != "store"}
        if doc["store"] == "shortcuts":
            self.store.write("DELETE FROM docs WHERE id=?", (doc["id"],))
        else:
            engine = self.hub.rules if doc["store"] == "rules" else self.hub.jobs
            original = engine.get(doc["id"])
            engine.remove(doc["id"])
        for run in self.store.runs(shortcut=doc["id"], states=("queued", "waiting", "input", "confirm"), limit=1000):
            run.update(state="discarded", finished=time.time())
            self.store.put_run(run)
        self.changed()
        return {"ok": True, "removed": {"store": doc["store"], "doc": original}}

    def restore(self, removed: Any) -> dict[str, Any]:
        """Put back what :meth:`remove` answered."""
        doc = removed.get("doc") if isinstance(removed, dict) else None
        if not isinstance(doc, dict) or not doc.get("id"):
            return {"ok": False, "status": 400, "error": "removed: what /remove answered"}
        if removed.get("store") in ("rules", "jobs"):
            return self._add_there(removed["store"], doc)
        if self.store.rows("SELECT 1 FROM docs WHERE id=?", (doc["id"],)):
            return {"ok": False, "status": 409, "error": "Ya está / it is already there"}
        self._put(doc)
        return {"ok": True, "shortcut": self.view(self.get_doc(doc["id"]))}

    # -- how one looks --------------------------------------------------------------------------------------------------------------------
    def view(self, doc: dict[str, Any], *, whole: bool = True) -> dict[str, Any]:
        store, parts = doc.get("store") or "shortcuts", self.words().parts(doc)
        apps = [a for a in ([doc["when"].get("app"), (doc.get("with") or {}).get("app")] + [s["app"] for s in parts["steps"]]) if a]
        out = {"id": doc.get("id") or "", "store": store, "name": both(doc["name"]), "on": doc["on"], "kind": doc["when"].get("on") or "", "result": doc["result"], "places": doc["places"],
               "says": parts["whole"], "parts": parts, "apps": list(dict.fromkeys(apps)), "problems": self.wrong(doc)}
        if whole:
            out["doc"] = {k: v for k, v in doc.items() if k not in ("runs", "last", "last_run_ts", "created_ts", "updated_ts", "on_since", "fails", "came_from")}
        if store == "shortcuts":
            out.update(runs=int(doc.get("runs") or 0), last=doc.get("last"), was=(doc.get("came_from") or {}).get("store") or "")
            fails = doc.get("fails") or {}
            if fails.get("until", 0) > time.time():
                out["resting"] = {"until": iso_of(fails["until"]), "error": fails.get("error")}
            if doc["when"].get("on") == "time" and doc["on"]:
                due = self._next(doc, time.time())
                out["next"] = iso_of(due) if due else None
        elif store in ("rules", "jobs"):
            raw = (self.hub.rules if store == "rules" else self.hub.jobs).get(doc["id"]) or {}
            last = raw.get("last")
            mine = next(iter(self.store.runs(shortcut=doc["id"], limit=1)), None)
            if mine and (not last or mine["ts"] > float(last.get("ts") or 0)):
                last = {"ts": mine["ts"], "ok": mine["state"] in ("done", "skipped"), "state": mine["state"], **({"error": mine["error"]["es"]} if mine.get("error") else {})}
            out.update(runs=int(raw.get("runs") or 0), last=last)
            if store == "jobs" and doc["on"] and raw.get("next_run_ts"):
                out["next"] = iso_of(raw["next_run_ts"])
        return out

    def list(self) -> dict[str, Any]:
        def seen(states: tuple[str, ...], limit: int, **more: Any) -> list[dict[str, Any]]:
            return [self.runner.view(r) for r in self.store.runs(states=states, limit=limit, **more)]
        return {"ok": True, "version": self._version, "shortcuts": [self.view(d, whole=False) for d in self.everything()], "procedures": self.procedures(),
                "waiting": seen(("waiting", "input", "confirm"), 60), "going": seen(("queued", "running"), 30),
                "failed": [r for r in seen(("failed",), 20, since=time.time() - 3 * 86400) if r["mode"] != "trial"]}

    def one(self, doc_id: Any) -> dict[str, Any]:
        doc = self.get_doc(doc_id)
        return {"ok": True, "shortcut": self.view(doc), "runs": self.runs_of(doc["id"], 30)} if doc else dict(_GONE)

    def runs_of(self, doc_id: str = "", limit: int = 50) -> list[dict[str, Any]]:
        """The runs, newest first; those of a rule or a job come from the log of the Hub too."""
        rows = [self.runner.view(r) for r in self.store.runs(shortcut=doc_id, limit=limit)]
        if not doc_id or self.hub.rules.get(doc_id) or self.hub.jobs.get(doc_id):
            words = self.words()
            for event in self.hub.events.query(type="hub.rule.ran|hub.job.ran", limit=2000 if doc_id else limit):
                data = event["data"]
                owner = data.get("rule") or data.get("job")
                if doc_id and owner != doc_id:
                    continue
                source = self.hub.events.get(int(data["event_id"])) if data.get("event_id") else None
                said = source["data"] if source and isinstance(source.get("data"), dict) else {}
                steps = []
                for i, r in enumerate(r for r in data.get("results") or [] if isinstance(r, dict)):
                    step = {"do": r.get("kind"), **{k: r[k] for k in ("app", "tool", "type", "name") if r.get(k)}}
                    steps.append({"id": f"s{i + 1}", "do": r.get("kind"), "state": "done" if r.get("ok") else "failed", "app": r.get("app") or "", "ms": r.get("ms"),
                                  "es": words.step(step, "es")["text"], "en": words.step(step, "en")["text"], **({"error": both(r["error"])} if r.get("error") else {})})
                rows.append({"id": f"log-{event['id']}", "shortcut": owner, "name": both(data.get("name") or owner), "state": "done" if data.get("ok") else "failed", "ts": event["ts"], "finished": event["ts"],
                             "by": "person" if data.get("manual") else "event" if data.get("rule") else "time", "mode": "run", "first": None, "held": None, "at": 0, "batch": "", "steps": steps,
                             "trigger": {"kind": "event" if data.get("rule") else "time", "type": data.get("event_type"), "event_id": data.get("event_id"), "ts": event["ts"], "title": str(said.get("title") or said.get("app") or "")}})
            rows.sort(key=lambda r: -r["ts"])
        return rows[:limit]

    def waiting(self) -> list[dict[str, Any]]:
        """What waits for the person, in the shape ``GET /api/waiting`` joins."""
        rows = []
        for run in self.store.runs(states=("waiting", "input", "confirm"), limit=60):
            shown = self.runner.view(run)
            first = shown.get("first") or {}
            rows.append({"id": f"shortcut:{run['id']}", "kind": "shortcut", "app": first.get("app") or "hub", "uri": first.get("uri") or "", "title": both(run["name"])[self.lang()], "text": shown.get("next") or run.get("note") or both(""),
                         "at": iso_of(run["ts"]), "expires": None, "actions": {"waiting": ["keep", "discard"], "input": ["answer", "discard"], "confirm": ["again", "skip", "discard"]}[run["state"]], "ref": run["id"],
                         "href": f"#hub/shortcuts?run={run['id']}"})
        return rows

    # -- the procedures of Faustus ---------------------------------------------------------------------------------------------------------------
    def procedures(self) -> list[dict[str, Any]]:
        """Its compiled procedures as they were last seen; asked again behind the answer."""
        if time.monotonic() - self._asked_procedures > PROCEDURES_S or not self._asked_procedures:
            self._asked_procedures = time.monotonic()
            threading.Thread(target=self._ask_procedures, name="shortcuts-procedures", daemon=True).start()
        found = self.store.rows("SELECT value FROM meta WHERE key='procedures'")
        return json.loads(found[0][0]) if found else []

    def _ask_procedures(self) -> None:
        try:
            found = self.faustus("GET", "/api/procedures", timeout=12.0)
            rows = found.get("procedures") if isinstance(found.get("procedures"), list) else found.get("items") if isinstance(found.get("items"), list) else None
            if found.get("ok") is False or rows is None or self._closing.is_set():
                return
            kept = json.dumps([{"id": str(p.get("id") or ""), "name": str(p.get("name") or ""), "intent": str(p.get("intent") or ""), "status": str(p.get("status") or ""), "phrases": [str(x) for x in p.get("phrases") or []][:4],
                                "params": [x for x in p.get("params") or [] if isinstance(x, dict)], "steps": len(p.get("steps") or []) if isinstance(p.get("steps"), list) else p.get("steps")}
                               for p in rows if isinstance(p, dict) and p.get("id")], ensure_ascii=False)
            before = self.store.rows("SELECT value FROM meta WHERE key='procedures'")
            if not before or before[0][0] != kept:
                self.store.write("INSERT OR REPLACE INTO meta(key, value) VALUES('procedures', ?)", (kept,))
                self.changed()
        except Exception:  # noqa: BLE001 - the page shows the last ones
            logger.debug("the procedures were not read", exc_info=True)

    def procedure(self, args: dict[str, Any]) -> dict[str, Any]:
        """``{id, act: "run" | "on" | "off", inputs?}``: they run and are switched in Faustus."""
        ident, act = quote(str(args.get("id") or ""), safe=""), str(args.get("act") or "run")
        if not ident:
            return {"ok": False, "status": 400, "error": "id"}
        if act == "run":
            return self.faustus("POST", f"/api/procedures/{ident}/run", {"inputs": args.get("inputs") or {}}, timeout=600.0)
        res = self.faustus("POST", f"/api/procedures/{ident}/status", {"status": "active" if act == "on" else "disabled"})
        self._ask_procedures()
        return res

    def gallery(self) -> list[dict[str, Any]]:
        lang, out = self.lang(), []
        taken = {d.get("from_gallery"): d["id"] for d in self._docs() if d.get("from_gallery")}
        materials, status = self.hub.facet("materials"), self.look.status()

        def known(app: Any) -> str:                                      # an app may answer to another id than the one its repo has
            found = self.hub.get(str(app or "")) if app else None
            return found.id if found is not None else str(app or "")
        for item in GALLERY:
            doc = tidy(json.loads(json.dumps(item)))
            for cond in doc["only"]:
                if isinstance(cond.get("value"), dict):
                    cond["value"] = cond["value"][lang]
            for part in (doc["when"], doc.get("with") or {}):
                if part.get("app"):
                    part["app"] = known(part["app"])
            for step in doc["steps"]:
                if "/" in str(step.get("to") or "") and not fm.is_type(step["to"]):
                    step["to"] = known(step["to"].split("/")[0]) + "/" + step["to"].split("/")[1]
            holder = self.look._start(doc) if materials else None
            for step in doc["steps"]:
                for key in ("text", "body"):
                    if isinstance(step.get(key), dict):
                        step[key] = step[key][lang]
                if step["do"] == "make" and holder is not None:
                    found = materials.registry().routes(holder, step["to"], status=status, trust=materials.trust(), limit=6)
                    best = next((r for r in found if len(r.steps) == 1 and r.steps[-1].tool == step.get("by")), None) or next(iter(found), None)
                    step["chain"] = [s.id for s in best.steps] if best else []
                    if best and best.export:
                        step["export"] = best.export
                step.pop("by", None)
                holder = self.look.after(holder, step) if materials else None
            doc["from_gallery"] = item["id"]
            shown = self.view({**doc, "store": "gallery"})
            apps = {str(x) for x in ([doc["when"].get("app"), (doc.get("with") or {}).get("app")] + [str(s.get("to") or "").split("/")[0] for s in doc["steps"] if "/" in str(s.get("to") or "")]) if x}
            shown.update(icon=item.get("icon") or "", taken=taken.get(item["id"]) or "", lacks=[a for a in sorted(apps) if self.hub.get(a) is None and not fm.is_type(a)])
            out.append(shown)
        return out

    def templates(self) -> list[dict[str, Any]]:
        """The rules and the jobs the Hub brings, as shortcuts to take; those already kept are left out."""
        kept = {fm._fold(r.get("name")) for r in [*self.hub.rules.list(), *self.hub.jobs.list()]}
        new = lambda rows: [r for r in rows if fm._fold(r.get("name")) not in kept]  # noqa: E731
        rows = [from_rule({**r, "id": f"g-{r['id']}", "enabled": False}) for r in new(example_rules())] + [from_job({**j, "id": f"g-job-{i}", "enabled": False}) for i, j in enumerate(new(jobs.example_jobs()))]
        return [self.view({**d, "store": "gallery"}) for d in rows]

    def tools_of(self, app_id: str) -> dict[str, Any]:
        """The tools of an app (or of the Hub, ``hub``) with their fields, for a step that calls one."""
        if app_id == "hub":
            from . import tools as hub_tools
            rows: Any = hub_tools.all_tools()
        else:
            found = self.hub.app_tools(app_id)
            if not found.get("ok"):
                return {"ok": False, "status": found.get("status") if isinstance(found.get("status"), int) and found["status"] >= 400 else 409, "error": str(found.get("error") or "")}
            rows = found.get("tools")
        out = []
        for tool in rows or []:
            if isinstance(tool, dict) and tool.get("name"):
                schema = tool.get("inputSchema") or tool.get("input_schema") or tool.get("parameters") or {}
                out.append({"name": tool["name"], "description": str(tool.get("description") or "").split("\n")[0][:300], "schema": schema if isinstance(schema, dict) else {},
                            "reads": bool((tool.get("annotations") or {}).get("readOnlyHint"))})
        return {"ok": True, "app": app_id, "tools": out}

    # -- what happens --------------------------------------------------------------------------------------------------------------------------
    def _heard(self, event: dict[str, Any]) -> None:
        kind = str(event.get("type") or "")
        if kind in ("materials.converted", "materials.failed"):
            self._queue.put(("parked", None))
        if not kind.startswith(_SKIP):
            self._queue.put(("event", event))

    def _loop(self) -> None:
        ticked = 0.0
        while not self._closing.is_set():
            try:
                what, load = self._queue.get(timeout=1.0)
            except queue.Empty:
                what, load = "", None
            try:
                if what == "things":
                    self.on_things(load)
                elif what == "event":
                    self.on_event(load)
                elif what == "parked":
                    self.runner.look_at_parked()
                if time.monotonic() - ticked >= 1.0:
                    ticked = time.monotonic()
                    self.tick()
            except Exception:  # noqa: BLE001 - one bad document never stops the rest
                if not self._closing.is_set():
                    logger.exception("the shortcuts missed something")

    def _live(self, kind: str) -> list[dict[str, Any]]:
        return [d for d in self._docs() if d.get("on") and d["when"].get("on") == kind]

    def _enqueue(self, doc: dict[str, Any], one: dict[str, Any], *, by: str, chain: Any = ()) -> dict[str, Any]:
        """A run of its own accord. In a rest it waits for its end; one of too many at once waits for a yes."""
        after = float((doc.get("fails") or {}).get("until") or 0)
        recent = self.store.rows("SELECT count(*) FROM runs WHERE shortcut=? AND ts>? AND state<>'discarded'", (doc["id"], time.time() - BURST_WINDOW_S))[0][0]
        crowd = recent >= BURST and by in ("thing", "event")
        run = self.runner.new(doc, one["trigger"], one.get("held"), by=by, event=one.get("event"), many=one.get("many"), chain=chain, batch=f"burst-{doc['id']}" if crowd else "",
                              state="waiting" if crowd else "queued", after=after if after > time.time() else 0.0,
                              note={"es": "Han llegado muchas cosas de golpe", "en": "Many things came in at once"} if crowd else None)
        self.changed()
        return run

    def on_event(self, event: dict[str, Any]) -> None:
        data = event.get("data") if isinstance(event.get("data"), dict) else {}
        via = [str(x) for x in data.get("_via") or []] or ([str(data["_via_rule"])] if data.get("_via_rule") else [])
        for doc in self._live("event"):
            if doc["id"] in via or len(via) >= MAX_CHAIN or not self.look.matches_event(doc, event) or self.look._excused(doc, event):
                continue
            one = self.look._event_input(doc, event)
            if self.look.meets(doc, one["held"], event) is not None or not self._rested(doc):
                continue
            for found in self.look._with(doc, one, time.time()):
                self._enqueue(doc, found, by="event", chain=via)

    def _rested(self, doc: dict[str, Any]) -> bool:
        """Whether its own pause between runs has gone by; it starts again now when it has."""
        now = time.time()
        if now - self._last_fire.get(doc["id"], 0.0) < float(doc.get("cooldown_s") or 0):
            return False
        self._last_fire[doc["id"]] = now
        return True

    def on_things(self, rows: list[dict[str, Any]]) -> None:
        now, docs = time.time(), self._live("thing")
        for row in rows:
            if row.get("gone"):
                self.store.write("DELETE FROM seen WHERE uri=?", (row["uri"],))
                self.store.write("DELETE FROM settling WHERE uri=?", (row["uri"],))
                continue
            before = self.store.rows("SELECT revision FROM seen WHERE uri=?", (row["uri"],))
            if before and before[0][0] == row["revision"]:
                continue
            new = not before
            self.store.write("INSERT OR REPLACE INTO seen(uri, revision, ts) VALUES(?,?,?)", (row["uri"], row["revision"], now))
            full = self.row(row["uri"]) or {}
            stamp = ts_of(full.get("created") or full.get("updated")) if new else now
            if new and stamp and now - stamp > 3600:
                continue                                                  # an app looked at for the first time brings its old things
            self.store.write("INSERT INTO changes(ts, uri, revision, new) VALUES(?,?,?,?)", (now, row["uri"], row["revision"], int(new)))
            for doc in docs:
                if not self.look.fits(doc["when"], row):
                    continue
                change = doc["when"].get("change") or "new"
                waiting = self.store.rows("SELECT new FROM settling WHERE doc=? AND uri=?", (doc["id"], row["uri"]))
                was_new = new or bool(waiting and waiting[0][0])
                if change == "new" and not was_new or change == "changed" and new or new and stamp and stamp < float(doc.get("on_since") or 0) - 5:
                    continue
                self.store.write("INSERT OR REPLACE INTO settling(doc, uri, due, new) VALUES(?,?,?,?)", (doc["id"], row["uri"], now + SETTLE_S["new" if was_new else "changed"], int(was_new)))

    def tick(self, now: Optional[float] = None) -> None:
        """Every second: the things that have stopped changing, the clocks, and the runs whose conversion has ended."""
        now = now or time.time()
        for doc_id, uri in self.store.rows("SELECT doc, uri FROM settling WHERE due<=? ORDER BY due", (now,)):
            self.store.write("DELETE FROM settling WHERE doc=? AND uri=?", (doc_id, uri))
            doc, row = self.get_doc(doc_id), self.row(uri)
            if not doc or not doc["on"] or not row or self.look.meets(doc, row) is not None:
                continue
            made = self.store.rows("SELECT chain FROM made WHERE uri=?", (uri,))
            chain = json.loads(made[0][0]) if made else []
            if doc_id in chain or len(set(chain)) >= MAX_CHAIN or not self._rested(doc):
                continue
            self._enqueue(doc, {"trigger": Looker._thing_trigger(row, doc["when"]), "held": row}, by="thing", chain=chain)
        for doc in self._live("time"):
            once = once_at(doc["when"]) if doc["when"].get("date") else 0.0
            if now < once if once else not self._due(doc, now):
                continue
            since = self.look.since_of(doc, now, float(doc.get("last_run_ts") or doc.get("on_since") or 0))
            self._touch(doc["id"], lambda d: d.update(last_run_ts=now, **({"on": False} if once else {})))   # a single date is over once it has come
            found = self.look.gather(doc, since, now)
            if not found:
                self._touch(doc["id"], lambda d: d.update(last={"ts": now, "ok": True, "state": "empty"}))
            for one in found:
                self._enqueue(doc, {"trigger": {"kind": "time", "ts": now, "title": (one.get("held") or one.get("joined") or {}).get("title") or ""}, **one}, by="time")
        self.runner.look_at_parked()

    def _due(self, doc: dict[str, Any], now: float) -> bool:
        job = self._as_job(doc)
        return month_due(doc["when"], now, max(float(job["last_run_ts"] or 0), float(job["created_ts"] or 0))) if doc["when"].get("month_day") else jobs.is_due(job, now)

    def _next(self, doc: dict[str, Any], now: float) -> Optional[float]:
        if doc["when"].get("date"):
            return once_at(doc["when"])
        return next(iter(month_times(doc["when"], now, now + 63 * 86400)), None) if doc["when"].get("month_day") else jobs.next_run(self._as_job(doc), now)

    @staticmethod
    def _as_job(doc: dict[str, Any]) -> dict[str, Any]:
        return {**doc["when"], "enabled": doc["on"], "last_run_ts": doc.get("last_run_ts"), "created_ts": doc.get("on_since") or doc.get("created_ts")}

    # -- by hand --------------------------------------------------------------------------------------------------------------------------------------
    def run(self, args: dict[str, Any], by: str = "person") -> dict[str, Any]:
        """Run one now: ``{id, uri? | uris? | event_id? | text? | path? | url?}``. Without a thing, on what it would take now; when the person has
        to choose it, ``{needs: "thing", recent}``."""
        doc = self.get_doc(args.get("id"))
        if doc is None:
            return dict(_GONE)
        wrong = self.wrong(doc)
        if wrong:
            return {"ok": False, "status": 422, "error": wrong[0]["es"] + " / " + wrong[0]["en"], "problems": wrong}
        return self._begin(doc, args, by, "run")

    def _begin(self, doc: dict[str, Any], args: dict[str, Any], by: str, mode: str, upto: str = "") -> dict[str, Any]:
        uris = [u for u in ([args.get("uri")] if args.get("uri") else args.get("uris") or []) if isinstance(u, str) and fm.parse_uri(u)]
        when, spec = doc["when"].get("on"), doc.get("with") or {}
        given = [self.look._chosen(doc, {"uri": u}, []) for u in uris] if uris else [self.look._chosen(doc, args, [])] if any(args.get(k) for k in ("event_id", "text", "path", "url")) else None
        if given is not None:
            inputs = [g for g in given if g]
            if not inputs:
                return {"ok": False, "status": 404, "error": "Esa cosa ya no está / that thing is gone"}
            if spec.get("as") == "together" and len(inputs) > 1:
                inputs = [{"trigger": {"kind": "button", "ts": time.time()}, "held": None, "many": [i["held"]["uri"] for i in inputs]}]
        elif when == "thing" or spec.get("from") == "selected":
            recent = self.look.inputs(doc, limit=12)
            if not args.get("latest"):
                return {"ok": True, "needs": "thing", "id": doc.get("id"), "name": both(doc["name"]), "takes": {k: v for k, v in (doc["when"] if when == "thing" else spec).items() if k in ("type", "app", "kind")},
                        "recent": [self.look._brief(i) for i in recent]}
            inputs = recent[:1]
        else:
            inputs = self.look.inputs(doc, limit=1 if when == "event" or mode == "trial" else 50)
        if not inputs:
            return {"ok": True, "run": None, "nothing": True, "says": {"es": "No hay nada nuevo con lo que hacerlo", "en": "There is nothing new to do it with"}}
        batch = f"batch-{int(time.time() * 1000):x}" if len(inputs) > 1 else ""
        runs = [self.runner.new(doc, {**i["trigger"], "kind": i["trigger"].get("kind") or "button"}, i.get("held"), by=by, event=i.get("event"), many=i.get("many"), mode=mode, upto=upto, batch=batch) for i in inputs]
        self.changed()
        return {"ok": True, "run": self.runner.view(runs[0]), "runs": [r["id"] for r in runs]}

    def attempt(self, args: dict[str, Any], by: str = "person") -> dict[str, Any]:
        """Try a document that may not be kept yet, for real, up to a step: ``{doc, uri? | event_id?, upto?}``."""
        doc = tidy(args.get("doc"))
        if not doc["steps"]:
            return {"ok": False, "status": 400, "error": "Añade al menos un paso / add at least one step"}
        upto = str(args.get("upto") or "")
        last = next((i for i, s in enumerate(doc["steps"]) if s["id"] == upto), len(doc["steps"]) - 1)
        wrong = self.wrong({**doc, "steps": doc["steps"][:last + 1]})
        if wrong:
            return {"ok": False, "status": 422, "error": wrong[0]["es"] + " / " + wrong[0]["en"], "problems": wrong}
        return self._begin(doc, {**args, "latest": True}, by, "trial", upto)

    # -- when a run stops ------------------------------------------------------------------------------------------------------------------------------
    def run_paused(self, run: dict[str, Any]) -> None:
        self.changed()
        if run["mode"] == "trial":
            return
        shown, lang = self.runner.view(run), self.lang()
        self._emit("shortcut.waiting", {"shortcut": run["shortcut"], "name": run["name"], "run": run["id"], "state": run["state"], "title": (run.get("first") or {}).get("title") or "", "next": shown.get("next")})
        self._tell(run, both(run["name"])[lang], (shown.get("next") or run.get("note") or {}).get(lang) or "", f"wait:{run['id']}")

    def count_run(self, run: dict[str, Any]) -> Optional[dict[str, Any]]:
        """Keep how a run ended with its shortcut, and make it rest when it keeps failing: ``{until, tell}``."""
        if run["mode"] == "trial":
            return None
        ok, now = run["state"] in ("done", "skipped"), time.time()
        error, tell = (run.get("error") or {}).get("es") or "", []

        def count(doc: dict[str, Any]) -> None:
            doc["runs"] = int(doc.get("runs") or 0) + 1
            doc["last"] = {"ts": now, "ok": ok, "state": run["state"], "run": run["id"], **({"error": error} if error else {})}
            if ok:
                doc.pop("fails", None)
            elif run["by"] not in BY_PERSON:
                fails = doc.get("fails") or {}
                n = int(fails.get("n") or 0) + 1 if fails.get("error") == error else 1
                if n in (1, PAUSE_AFTER):
                    tell.append(n)
                doc["fails"] = {"error": error, "n": n, "until": now + PAUSES_S[min(n - PAUSE_AFTER, len(PAUSES_S) - 1)] if n >= PAUSE_AFTER else 0}
        doc = self._touch(run["shortcut"], count) or {}
        until = (doc.get("fails") or {}).get("until") or 0
        if until:
            self.store.write("UPDATE runs SET after=? WHERE shortcut=? AND state='queued'", (until, run["shortcut"]))
        return {"until": until, "tell": bool(tell)}

    def run_over(self, run: dict[str, Any], said: Optional[dict[str, Any]]) -> None:
        self.changed()
        if said is None:
            return
        ok, until, held = run["state"] in ("done", "skipped"), said["until"], run.get("held") or {}
        self._emit("shortcut.ran", {"shortcut": run["shortcut"], "name": run["name"], "run": run["id"], "ok": ok, "state": run["state"], "by": run["by"], "title": held.get("title") or "", "result": held.get("uri") or ""})
        if said["tell"]:
            es, error = self.lang() == "es", (run.get("error") or {}).get("es") or ""
            clock = time.strftime("%H:%M", time.localtime(until))
            rest = (f" Descansa hasta las {clock}." if es else f" It rests until {clock}.") if until else ""
            why = (run.get("error") or {}).get("es" if es else "en") or error
            key = hashlib.sha1(f"{run['shortcut']} {error} {bool(until)} {int(time.time() // 86400)}".encode()).hexdigest()[:16]
            self._tell(run, both(run["name"])["es" if es else "en"], ("Ha fallado: " if es else "Failed: ") + why.rstrip(".") + "." + rest, f"fail:{key}")
        if int(run["ts"]) % 50 == 0:
            self.store.prune()

    def _emit(self, kind: str, data: dict[str, Any]) -> None:
        try:
            self.hub.events.emit(kind, data)
        except Exception:  # noqa: BLE001
            logger.debug("%s was not published", kind, exc_info=True)

    def _tell(self, run: dict[str, Any], title: str, body: str, key: str) -> None:
        notify = self.hub.facet("notify")
        if notify is None:
            return
        base = str(getattr(self.hub.config, "url", "") or "").rstrip("/")
        try:
            notify.send(title, body, app="hub", url=f"{base}/#hub/shortcuts?run={run['id']}" if base else "", group="shortcuts", dedupe_key=f"shortcut:{key}")
        except Exception:  # noqa: BLE001
            logger.exception("could not tell the person")

    def decide(self, args: dict[str, Any]) -> dict[str, Any]:
        """The person's answer about a run, or about all of a batch (``batch`` with ``shortcut``)."""
        decision = str(args.get("decision") or "")
        if args.get("batch"):
            runs = [r for r in self.store.runs(shortcut=str(args.get("shortcut") or ""), states=("discarded",) if decision == "undo" else ("waiting",), limit=2000, oldest=True) if r.get("batch") == args["batch"]]
            return {"ok": True, "decided": sum(1 for r in runs if self.runner.decide(r["id"], decision).get("ok"))}
        return self.runner.decide(str(args.get("run") or ""), decision, args.get("args"))

    # -- buttons -----------------------------------------------------------------------------------------------------------------------------------------
    def buttons(self, place: str = "palette", uri: str = "", type_: str = "") -> dict[str, Any]:
        """The shortcuts the person can press in a place. With a thing chosen, those that take it; without, in Ctrl K, those that need none."""
        row = self.row(uri) if uri else None
        if row is None and type_ and fm.is_type(type_):
            row = {"uri": uri, "app": "", "kind": "", "type": type_}
        out, words = [], self.words()
        for doc in self.everything():
            on = doc["when"].get("on")
            if place not in doc["places"] or on == "button" and not doc["on"]:
                continue
            spec = doc.get("with") or {}
            takes = doc["when"] if on == "thing" else spec if spec.get("from") == "selected" else None
            if row is not None and (takes is None or not self.look.fits(takes, row)) or row is None and takes is not None and place == "palette":
                continue
            made = next((s for s in doc["steps"] if s.get("do") == "make" and s.get("to")), None)
            end = str((made or {}).get("to") or "")
            kind = self.hub.facet("materials").registry().kinds.get(tuple(end.split("/", 1))) if "/" in end and self.hub.facet("materials") else None
            icon = str(doc.get("icon") or "") or (fm.split_type(kind["type"])[0] if kind else fm.split_type(end)[0] if fm.is_type(end) else "play")
            out.append({"id": doc["id"], "name": both(doc["name"]), "icon": icon, "takes": {k: takes[k] for k in ("type", "app", "kind") if takes.get(k)} if takes else None,
                        "does": {x: "; ".join(words.step(s, x)["text"] for s in doc["steps"]) for x in ("es", "en")}, "result": doc["result"], "path": f"/s/{doc['id']}"})
        return {"ok": True, "place": place, "buttons": out}

    def place(self, doc_id: Any, places: Any) -> dict[str, Any]:
        """Where its button is: any of ``home``, ``palette``, ``phone``."""
        doc = self.get_doc(doc_id)
        if doc is None:
            return dict(_GONE)
        kept = [p for p in PLACES if p in (places or [])]
        if doc["store"] == "shortcuts":
            self._touch(doc["id"], lambda d: d.update(places=kept))
        else:
            self.store.write("INSERT OR REPLACE INTO places(id, places) VALUES(?,?)", (doc["id"], json.dumps(kept)))
            self.changed()
        return {"ok": True, "shortcut": self.view(self.get_doc(doc["id"]), whole=False)}

    # -- HTTP ---------------------------------------------------------------------------------------------------------------------------------------------
    def get(self, req: Request) -> Optional[Any]:
        if req.path.startswith("/s/") and _PAGE.is_file():
            return self._page(req.path[3:])
        if req.path != ROUTE and not req.path.startswith(ROUTE + "/"):
            return None
        denied = deny_anonymous(req)
        if denied:
            return denied
        rest = req.path[len(ROUTE):]
        if rest == "":
            return {"ok": True, "version": self._version, "same": True} if req.q("version") == str(self._version) else self.list()
        if rest == "/one":
            return self.one(req.q("id"))
        if rest == "/run":
            run = self.runner.wait(str(req.q("id") or ""), min(25.0, float(req.q_int("wait", 0))))
            return {"ok": True, "run": self.runner.view(run)} if run else {"ok": False, "status": 404, "error": "Ya no está / it is gone"}
        if rest == "/runs":
            return {"ok": True, "runs": self.runs_of(req.q("id") or "", max(1, min(300, req.q_int("limit", 60))))}
        if rest == "/catalogue":
            return self.look.catalogue()
        if rest == "/gallery":
            return {"ok": True, "gallery": self.gallery(), "templates": self.templates()}
        if rest == "/tools":
            return self.tools_of(req.q("app") or "")
        if rest == "/buttons":
            return self.buttons(req.q("place") or "palette", req.q("uri") or "", req.q("type") or "")
        if rest == "/waiting":
            return {"ok": True, "waiting": self.waiting()}
        if rest == "/things":
            spec = {k: req.q(k) for k in ("type", "app", "kind", "q") if req.q(k)}
            return {"ok": True, "things": [view_of(r) for r in self.look.rows(spec, limit=max(1, min(100, req.q_int("limit", 24))))]}
        return None

    def post(self, req: Request) -> Optional[Any]:
        if not req.path.startswith(ROUTE + "/"):
            return None
        denied = deny_anonymous(req)
        if denied:
            return denied
        body = req.body if isinstance(req.body, dict) else {}
        by, ident = "agent" if req.agent() else "person", str(body.get("id") or "")
        ways = {
            "/save": lambda: self.save(body.get("doc")), "/remove": lambda: self.remove(ident), "/restore": lambda: self.restore(body.get("removed")), "/back": lambda: self.put_back(ident),
            "/switch": lambda: self.switch(ident, body.get("on") is True), "/place": lambda: self.place(ident, body.get("places")), "/run": lambda: self.run(body, by), "/try": lambda: self.attempt(body, by),
            "/decide": lambda: self.decide(body), "/preview": lambda: self.look.preview(body.get("doc"), body.get("input")), "/past": lambda: self.look.past(body.get("doc"), float(body.get("days") or 7)),
            "/options": lambda: self.look.options(body.get("doc"), str(body.get("after") or "")), "/fields": lambda: self.look.fields(body.get("doc")), "/check": lambda: self.check(body.get("doc")),
            "/write": lambda: self.write(str(body.get("text") or ""), str(body.get("lang") or ""), body.get("model") is not False, keep=body.get("save") is True), "/procedure": lambda: self.procedure(body),
        }
        way = ways.get(req.path[len(ROUTE):])
        return way() if way else None

    def check(self, raw: Any) -> dict[str, Any]:
        doc = tidy(raw)
        asks = {s["id"]: self.look._asks(s) for s in doc["steps"] if s.get("do") == "make"} if self.hub.facet("materials") else {}
        return {"ok": True, "doc": doc, "problems": self.wrong(doc), "parts": self.words().parts(doc), "asks": {k: v for k, v in asks.items() if v}}

    def write(self, text: str, lang: str = "", model: bool = True, keep: bool = False) -> dict[str, Any]:
        """A document from a sentence; ``keep`` saves it, switched off, and says where it opens."""
        res = self.reader.write(text, lang if lang in ("es", "en") else self.lang(), model=model)
        if res.get("ok"):
            res.update({k: v for k, v in self.check(res["doc"]).items() if k != "ok"})
            if keep:
                res["saved"] = self.save({**res["doc"], "on": False}).get("shortcut")
                res["url"] = self._address(f"id={res['saved']['id']}") if res["saved"] else ""
        return res

    def _address(self, query: str = "") -> str:
        base = str(getattr(self.hub.config, "url", "") or "").rstrip("/")
        return f"{base}/#hub/shortcuts" + (f"?{query}" if query else "")

    # -- what can be done (facet ``can``) -------------------------------------------------------------------------------------------------------
    def can_do(self) -> list[dict[str, Any]]:
        """The ones that are a button somewhere, to be found by what they do and asked for out loud."""
        words = self.words()
        return [{"id": d["id"], "does": both(d["name"]), "words": " ".join(words.parts(d)["whole"].values()), "act": "shortcut", "safety": "asks" if d["result"] == "propose" else "safe"}
                for d in self.everything() if d["places"] and (d["on"] or d["when"].get("on") != "button")]

    def can_start(self, ident: str, args: dict[str, Any]) -> dict[str, Any]:
        res = self.run({"id": ident, "latest": True, **({"uri": args["uri"]} if args.get("uri") else {}), **({"text": args["text"]} if args.get("text") else {})})
        run = res.get("run")
        return {**res, **({"state": run["state"], "url": ""} if run else {})}

    def _page(self, doc_id: str) -> Any:
        """A page with one button, to keep on the phone's home screen."""
        if doc_id.endswith(".webmanifest"):
            doc_id = doc_id.removesuffix(".webmanifest")
            doc = self.get_doc(doc_id)
            name = both(doc["name"])[self.lang()] if doc else "Hoard"
            body = {"id": f"/s/{doc_id}", "name": name, "short_name": name[:24], "start_url": f"/s/{doc['id']}" if doc else "/", "scope": "/s/", "display": "standalone", "background_color": "#1c1a14", "theme_color": "#1c1a14",
                    "icons": [{"src": "/ui/hub-icon-128.png", "sizes": "128x128", "type": "image/png"}]}
            return Reply(body=json.dumps(body, ensure_ascii=False).encode("utf-8"), content_type="application/manifest+json; charset=utf-8")
        return Reply(body=_PAGE.read_bytes(), content_type="text/html; charset=utf-8", headers={"Cache-Control": "no-cache"})

    # -- tools ------------------------------------------------------------------------------------------------------------------------------------------------
    @classmethod
    def tools(cls) -> list[dict[str, Any]]:
        def tool(name: str, description: str, props: dict[str, Any], required: tuple[str, ...] = (), read: bool = False) -> dict[str, Any]:
            return {"name": name, "description": description, "inputSchema": {"type": "object", "properties": props, "additionalProperties": False, **({"required": list(required)} if required else {})},
                    **({"annotations": {"readOnlyHint": True}} if read else {})}
        text = {"type": "string"}
        ident = {"type": "string", "description": "Its id, or its name."}
        doc = {"type": "object", "description": "{name, when: {on: thing|event|time|button, ...}, with?, only?, steps: [{do, ...}], result: do|propose, places?, on?}. hub_shortcut_write makes one from a sentence; "
                                                "hub_shortcut_options lists the steps that are possible after each one."}
        given = {"uri": {"type": "string", "description": "hoard://<app>/<kind>/<id> to work on"}, "event_id": {"type": "integer", "description": "An event of the log to work on"}}
        return [
            tool("hub_shortcuts", "Everything that runs on its own: shortcuts, rules, scheduled jobs and Faustus's procedures, with what each does in one sentence, its last and next run and what waits for the person / atajos.\n"
                 "id: one whole, with its document and its runs. gallery=true: ten ready to take. Read only. Keywords: atajos, automatismos, automatizaciones, reglas, qué corre solo.",
                 {"id": ident, "gallery": {"type": "boolean"}}, read=True),
            tool("hub_shortcut_write", "Make a shortcut from a sentence / montar un atajo a partir de una frase.\nAnswers the document, its sentences, what it lacks, what could not be placed (missing) and, in notes, what no app tells or cannot be told apart. With save=true it "
                 "is kept, switched off. Example: {\"text\": \"cuando grabe una reunión, transcríbela y avísame\"}. Keywords: crear atajo, automatizar, cuando pase esto haz.",
                 {"text": text, "lang": {"type": "string", "enum": ["es", "en"]}, "save": {"type": "boolean", "default": False}}, ("text",)),
            tool("hub_shortcut_save", "Create or change a shortcut, a rule or a job / guardar un atajo.\nWith doc.id it changes that one, wherever it lives. on=true switches it on; it must have no problems. Look at it first with "
                 "hub_shortcut_preview and hub_shortcut_past.", {"doc": doc}, ("doc",)),
            tool("hub_shortcut_switch", "Switch a shortcut, a rule or a job on or off / encender o apagar un atajo.", {"id": ident, "on": {"type": "boolean"}}, ("id", "on")),
            tool("hub_shortcut_remove", "Delete a shortcut, a rule or a job / eliminar un atajo.\nThe answer (removed) puts it back with restore.", {"id": ident, "restore": {"type": "object", "description": "What an earlier removal answered."}}),
            tool("hub_shortcut_options", "The steps that are possible first, or after a step, from what would be in hand / qué pasos se pueden poner.\nWorked out from what the installed apps take and give; each option has its step "
                 "ready to put in the document.", {"doc": doc, "after": {"type": "string", "description": "A step id; empty for the first."}}, ("doc",), True),
            tool("hub_shortcut_preview", "What came in last and what each step would leave, without doing anything / ver qué haría un atajo.", {"id": ident, "doc": doc, **given}, read=True),
            tool("hub_shortcut_past", "The runs a shortcut would have had in the last days / probar un atajo con el pasado.\nWith what each would have worked on and why others would not have started it.",
                 {"id": ident, "doc": doc, "days": {"type": "number", "minimum": 1, "maximum": 366, "default": 7}}, read=True),
            tool("hub_shortcut_run", "Run a shortcut now, also one that is off / ejecutar un atajo.\nuri: the thing to do it with; without it, the one it would take now (latest=true for those that need one). Waits wait_s (20). "
                 "Keywords: haz el atajo, ponme a escribir, lánzalo.", {"id": ident, **given, "text": {"type": "string", "description": "A text to do it with, instead of a thing"}, "latest": {"type": "boolean"},
                                                                       "wait_s": {"type": "number", "minimum": 0, "maximum": 100, "default": 20}}, ("id",)),
            tool("hub_shortcut_runs", "What the shortcuts have done, and how one run went, step by step / historial de los atajos.", {"id": ident, "run": text, "limit": {"type": "integer", "minimum": 1, "maximum": 200, "default": 30}}, read=True),
            tool("hub_shortcut_decide", "Carry out the person's answer about a run that waits / decidir lo que un atajo propone.\nkeep (do it), discard, undo, again (a failed or lost step), skip (take that step as done), answer "
                 "(args: what it asked for). Only when the person said it.", {"run": text, "decision": {"type": "string", "enum": ["keep", "discard", "undo", "again", "skip", "answer"]}, "args": {"type": "object"}}, ("run", "decision")),
            tool("hub_shortcut_place", "Put the button of a shortcut on the front page, in Ctrl K or on the phone / poner un atajo como botón.",
                 {"id": ident, "places": {"type": "array", "items": {"type": "string", "enum": list(PLACES)}}}, ("id", "places")),
        ]

    def handlers(self) -> dict[str, Any]:
        def clean(answer: dict[str, Any]) -> dict[str, Any]:
            if isinstance(answer.get("status"), int):
                answer.pop("status")
            return answer

        def doc_of(a: dict[str, Any]) -> Any:
            return a["doc"] if isinstance(a.get("doc"), dict) else self.get_doc(a.get("id"))

        def ident(a: dict[str, Any]) -> str:
            return str((self.get_doc(a.get("id")) or {}).get("id") or "")

        def shortcuts(a: dict[str, Any]) -> dict[str, Any]:
            if a.get("gallery"):
                return {"ok": True, "gallery": self.gallery()}
            if a.get("id"):
                return self.one(a["id"])
            found = self.list()
            found["shortcuts"] = [{k: s.get(k) for k in ("id", "store", "name", "on", "says", "places", "runs", "last", "next", "resting", "problems") if s.get(k) not in (None, [], "")} for s in found["shortcuts"]]
            return found

        def write(a: dict[str, Any]) -> dict[str, Any]:
            return self.write(str(a.get("text") or ""), str(a.get("lang") or ""), keep=bool(a.get("save")))

        def run(a: dict[str, Any]) -> dict[str, Any]:
            res = self.run(a, by="agent")
            if res.get("run"):
                wait = a.get("wait_s", 20)
                done = self.runner.wait(res["run"]["id"], float(wait) if isinstance(wait, (int, float)) else 20.0)
                res["run"] = self.runner.view(done) if done else res["run"]
            return res

        def runs(a: dict[str, Any]) -> dict[str, Any]:
            if a.get("run"):
                found = self.store.run(a["run"])
                return {"ok": True, "run": self.runner.view(found)} if found else {"ok": False, "error": "no such run"}
            return {"ok": True, "runs": self.runs_of(ident(a) if a.get("id") else "", int(a.get("limit") or 30))}

        def missing(a: dict[str, Any]) -> Optional[dict[str, Any]]:
            return None if doc_of(a) else {"ok": False, "error": "id or doc: which shortcut"}
        return {
            "hub_shortcuts": lambda a: clean(shortcuts(a)), "hub_shortcut_write": lambda a: clean(write(a)), "hub_shortcut_save": lambda a: clean(self.save(a.get("doc"))),
            "hub_shortcut_switch": lambda a: clean(self.switch(ident(a), a.get("on") is True)), "hub_shortcut_remove": lambda a: clean(self.restore(a["restore"]) if a.get("restore") else self.remove(ident(a))),
            "hub_shortcut_options": lambda a: self.look.options(a.get("doc"), str(a.get("after") or "")),
            "hub_shortcut_preview": lambda a: missing(a) or self.look.preview(doc_of(a), {k: a[k] for k in ("uri", "event_id") if a.get(k)} or None),
            "hub_shortcut_past": lambda a: missing(a) or self.look.past(doc_of(a), float(a.get("days") or 7)), "hub_shortcut_run": lambda a: clean(run(a)), "hub_shortcut_runs": runs,
            "hub_shortcut_decide": lambda a: clean(self.decide(a)), "hub_shortcut_place": lambda a: clean(self.place(a.get("id"), a.get("places"))),
        }


class _Titles:
    """Titles by address, asked when a sentence needs one."""

    def __init__(self, facet: ShortcutsFacet):
        self.facet = facet

    def get(self, uri: Any, default: Any = None) -> Any:
        row = self.facet.row(uri) if uri else None
        return row["title"] if row else default


class _Nothing:
    """A registry with nothing in it, for a Hub without the materials facet."""

    names: dict[str, str] = {}
    kinds: dict[tuple[str, str], dict[str, Any]] = {}
    accepts: list[Any] = []
    delivers: dict[str, list[Any]] = {}
    declared: dict[str, Any] = {}


__all__ = ["ShortcutsFacet"]

"""Find anything of the family (facet ``find``): some words, however they come out, and the thing appears, in whatever
app it is and also when that app is stopped, with the passage that answers.

``GET /api/find?q=el pdf del seguro que me mandaron en otoño`` answers with things (the rows of ``GET /api/things``) that can
be looked at, converted, carried and asked about, each with the piece of its content that matches. The index is one file
(:mod:`find_index`), read with :mod:`find_words` and :mod:`hoard_link.encoder`. It is filled from what the Hub already
hears, never by walking disks:

* the things of :mod:`materials`, when it says something is new, changed or gone;
* their content, asked to its app one at a time (``/api/family/material`` when it has a text, its preview otherwise);
* what the memory (Mopple) keeps of any app, through ``GET /api/store/feed``;
* the names of what each thing is linked to (:mod:`refs`).

Nobody waits for it and it makes nobody wait: one step at a time, at the lowest priority, resting four times what each step
took, and still while somebody searches or the computer is busy. The words of a thing are there at once; its content and
its meaning arrive later, newest first.
"""

from __future__ import annotations

import ctypes
import json
import logging
import os
import sqlite3
import threading
import time
from collections import deque
from datetime import date
from typing import Any, Optional
from urllib.parse import quote

from .. import encoder, fam_materials as fm
from . import find_memory as fmem, find_words as fw
from .facets import Facet, Request, deny_anonymous
from .find_index import FindIndex

logger = logging.getLogger("hoard_hub.find")

START_S = 45.0                 # the Hub starts first
REST = 4.0                     # rest per second of work
AFTER_SEARCH_S = 4.0
BUSY_CPU = float(os.environ.get("HOARD_FIND_BUSY_CPU") or 60.0)
STARVED_S = 20.0
IDLE_S = 900.0                 # the model leaves the memory after this long without use
LATER_S = 600.0                # a few new passages wait this long for company before the model is brought in for them
LIST_ALL_S = 86400.0
WAKE_S, VISIT_S = 1200.0, 120.0 # now and then one app that sleeps is woken, for this long at most, to read what nobody has read of it
MEMORY_S = 120.0
MEMORY_URIS_S = 7 * 86400.0
SURE, NEAR = 0.65, 0.08        # :meth:`FindFacet.which`: good enough by itself, and too close to the next to choose
FEW, PART = 0.4, 0.6
NAMED = 0.85                    # this much of what was asked is in the title: the phrase is the name of that thing
#: Formats whose text says it all, best first.
READABLE = ("text/markdown", "page/markdown", "recipe/markdown", "document/md", "text/plain", "document/txt", "text/srt", "text/vtt", "text/html", "page/html", "code/text")
#: Types whose preview costs the app real work (waves, meshes, slides): only the preview somebody already looked at is read.
COSTLY = frozenset({"audio", "video", "mesh", "print", "image", "deck", "voice", "design", "model"})
SKIP_KINDS = frozenset({"brain-record", "migration-record", "migration", "history", "refresh-status", "vault-trash-file"})
MEMORY_TYPES = {"note": "text", "memory": "text", "document": "document", "page": "page", "link": "page", "person": "contact", "contact": "contact", "recipe": "recipe",
                "task": "task", "image": "image", "photo": "image", "video": "video", "audio": "audio", "chapter": "text", "scene": "text", "character": "character", "place": "place"}


def text_of(blocks: Any) -> str:
    """What a preview says in words."""
    out: list[str] = []

    def both(v: Any) -> str:
        return str(v.get("es") or v.get("en") or "") if isinstance(v, dict) else str(v or "")
    for b in blocks if isinstance(blocks, list) else []:
        if not isinstance(b, dict):
            continue
        kind = b.get("as")
        if kind in ("text", "code"):
            out.append(str(b.get("text") or ""))
        elif kind == "table":
            columns = [str(c) for c in b.get("columns") or []]
            out.append(", ".join(columns) + ".")
            out += ["; ".join(str(c) for c in row if c not in (None, "")) + "." for row in (b.get("rows") or [])[:50] if isinstance(row, list)]
        elif kind == "facts":
            out += [f"{both(f.get('label'))}: {f.get('value')}." for f in b.get("items") or [] if isinstance(f, dict)]
        elif kind == "gallery":
            out += [str(i.get("alt") or "") + "." for i in b.get("images") or [] if isinstance(i, dict) and i.get("alt")]
        elif kind == "colors":
            out.append(", ".join(str(i.get("name") or "") for i in b.get("items") or [] if isinstance(i, dict)))
        else:
            out += [str(b.get(k)) for k in ("alt", "title", "site", "label") if isinstance(b.get(k), str) and b.get(k)]
        out += [str(c.get("title") or "") + "." for c in b.get("chapters") or [] if isinstance(c, dict)]
        out += [": ".join(p for p in (str(c.get("who") or ""), str(c.get("text") or "")) if p) for c in b.get("lines") or [] if isinstance(c, dict)]
    return "\n".join(t for t in out if t.strip(" .,;:"))


def lowest_priority() -> None:
    """This thread gives way to everything else on the computer."""
    try:
        if os.name == "nt":
            kernel = ctypes.windll.kernel32
            kernel.GetCurrentThread.restype = ctypes.c_void_p
            kernel.SetThreadPriority(ctypes.c_void_p(kernel.GetCurrentThread()), -15)
        else:
            os.setpriority(os.PRIO_PROCESS, threading.get_native_id(), 19)
    except Exception:  # noqa: BLE001 - it only goes at the usual priority
        pass


class FindFacet(Facet):
    id = "find"
    ui_scripts = ("find.js",)

    def __init__(self, hub: Any):
        super().__init__(hub)
        self.index = FindIndex(os.path.join(hub.config.data_dir, "find.db"))
        self.closing = threading.Event()
        self._wake = threading.Event()
        self._news: deque[dict[str, Any]] = deque()
        self._reconcile = True
        self._links_at = -1.0
        self._links: dict[str, str] = {}
        self._linked: Optional[set[str]] = set()                       # addresses whose links changed; None is all
        self._last_search = 0.0
        self._last_use = 0.0
        self._stepped = 0.0
        self._go_on = 0.0
        self._turn = False
        self._visiting: tuple[str, float] = ("", 0.0)
        self._visit_at = time.monotonic() + WAKE_S / 2
        self._first_bare = 0.0
        self._memory_at = 0.0
        self._looked_at = 0.0
        self._loading: Optional[threading.Thread] = None
        self._people: tuple[float, dict[str, list[str]]] = (0.0, {})
        self._installing: dict[str, Any] = {}
        self._thread: Optional[threading.Thread] = None
        self._doing = ""
        self.paused = self.index.meta("paused") == "1"
        self._off: list[Any] = []

    # -- life ----------------------------------------------------------------------------------------------------------------
    @property
    def materials(self) -> Any:
        return self.hub.facet("materials")

    def start(self) -> None:
        if self.materials is not None:
            self._off.append(self.materials.on_change(self._changed))
        self._off.append(self.hub.events.subscribe(self._heard))
        self._thread = threading.Thread(target=self._loop, name="find", daemon=True)
        self._thread.start()

    def close(self) -> None:
        self.closing.set()
        self._wake.set()
        for off in self._off:
            off()
        if self._thread:
            self._thread.join(5.0)
        self.index.close()

    def manifests_changed(self, _app_ids: list[str]) -> None:
        self._reconcile = True

    def _changed(self, rows: list[dict[str, Any]]) -> None:
        self._news.extend(rows)
        self._wake.set()

    def _heard(self, event: dict[str, Any]) -> None:
        kind = str(event.get("type") or "")
        if kind.startswith("refs."):
            data = event.get("data") if isinstance(event.get("data"), dict) else {}
            if self._linked is not None:
                self._linked.update(str(data[k]) for k in ("from", "to", "from_uri", "to_uri") if data.get(k))
        elif event.get("source") == "mopple":
            self._memory_at = min(self._memory_at, time.monotonic() - MEMORY_S + 10)

    # -- filling it --------------------------------------------------------------------------------------------------------------
    def _loop(self) -> None:
        lowest_priority()
        if self.closing.wait(START_S):
            return
        while not self.closing.is_set():
            started = time.monotonic()
            try:
                did = self.step()
            except sqlite3.ProgrammingError:
                return
            except Exception:  # noqa: BLE001 - the next step may go well
                logger.exception("a step of the index failed")
                did = False
                self.closing.wait(20.0)
            took = time.monotonic() - started
            if did:
                self.closing.wait(max(0.05, took * REST))
            else:
                self._doing = ""
                self._wake.wait(15.0)
                self._wake.clear()

    def busy(self) -> bool:
        """Whether something better is being done here now. On a computer that is always busy there is still a step now and then."""
        now = time.monotonic()
        if now - self._last_search < AFTER_SEARCH_S:
            return True
        if now < self._go_on:
            return False
        try:
            import psutil
            if psutil.cpu_percent(None) > BUSY_CPU:
                if now - self._stepped < STARVED_S:
                    return True
                self._go_on = now + STARVED_S / 4
        except Exception:  # noqa: BLE001
            pass
        self._stepped = now
        return False

    def step(self) -> bool:
        """One small piece of work; whether there was any. What is new first, then content, then meaning."""
        if self._take_news():
            return True
        if self.paused:
            return False
        if self.busy():
            self.closing.wait(3.0)
            return True
        self._turn = not self._turn                                  # content and meaning take turns: neither waits for all of the other
        content = (self._content, self._memory)
        for piece in (self._all_things, self._linked_names, self._whole_lists, *((*content, self._meaning) if self._turn else (self._meaning, *content)), self._seen_previews, self._visit):
            if piece():
                return True
        self._rest()
        return False

    def _row(self, r: dict[str, Any], source: str = "things") -> dict[str, Any]:
        """A row of the things of ``materials`` as the index wants it."""
        known = self.materials.registry().kinds.get((r["app"], r["kind"])) or {} if self.materials is not None else {}
        label = known.get("label") if isinstance(known.get("label"), dict) else {}
        names = " ".join(dict.fromkeys(str(v) for v in label.values() if v))
        project = r.get("project")
        formats = r.get("formats") or known.get("formats") or []
        return {"uri": r["uri"], "app": r["app"], "kind": r["kind"], "type": r["type"], "title": r["title"], "summary": r.get("summary") or "",
                "project": str((project or {}).get("title") or "") if isinstance(project, dict) else str(project or ""),
                "extra": names + ("\n" + self._links[r["uri"]] if r["uri"] in self._links else ""), "formats": [f for f in formats if isinstance(f, str)],
                "updated": r.get("updated") or "", "created": r.get("created") or "", "revision": r.get("revision") or "", "source": source}

    def _whole(self, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """The rows with what the notice of a change leaves out: when each thing was made and what this one can be saved as."""
        more = {r["uri"]: r for i in range(0, len(rows), 500)
                for r in self.materials.rows(f"SELECT uri, created, formats FROM things WHERE uri IN ({','.join('?' * len(rows[i:i + 500]))})", tuple(r["uri"] for r in rows[i:i + 500]))}
        return [{**r, "created": more[r["uri"]]["created"], "formats": json.loads(more[r["uri"]]["formats"])} if r["uri"] in more else r for r in rows]

    def _take_news(self) -> bool:
        rows, gone = [], []
        while self._news and len(rows) + len(gone) < 200:
            r = self._news.popleft()
            if r.get("gone"):
                gone.append(r["uri"])
            else:
                rows.append(r)
        if gone:
            self.index.drop(gone)
        if rows:
            self.index.put([self._row(r) for r in self._whole(rows)])
        return bool(rows or gone)

    def _all_things(self) -> bool:
        """Once, and when a manifest changes: what the list of things has and the index does not."""
        if not self._reconcile or self.materials is None:
            return False
        self._doing = "things"
        if self._linked is None or self._links_at < 0:
            self._read_links()
        have = self.index.known("things")
        rows = self.materials.all_rows()
        names = {r["uri"] for r in rows}
        self._reconcile = False
        for start in range(0, len(rows), 200):
            if self.closing.wait(0.02):
                return False
            self.index.put([self._row(r) for r in self._whole(rows[start:start + 200])])
        self.index.drop([u for u in have if u not in names])
        return True

    def _read_links(self) -> None:
        refs = self.hub.facet("refs")
        self._links_at, out = time.monotonic(), {}
        if refs is not None:
            with refs._lock:
                edges = refs._db.execute("SELECT from_uri, to_uri, from_label, to_label FROM edges ORDER BY id DESC LIMIT 60000").fetchall()
            for one, two, one_label, two_label in edges:
                for uri, label in ((one, two_label), (two, one_label)):
                    if label and len(out.setdefault(uri, [])) < 6 and label not in out[uri]:
                        out[uri].append(str(label)[:90])
        self._links = {u: ", ".join(names) for u, names in out.items()}

    def _linked_names(self) -> bool:
        if not self._linked or time.monotonic() - self._links_at < 30.0:
            return False
        changed, self._linked = self._linked, set()
        self._read_links()
        rows = [r for r in (self.materials._kept(ref) for ref in map(fm.parse_uri, changed) if ref) if r] if self.materials is not None else []
        self.index.put([self._row({**r, "project": r["project_title"], "formats": json.loads(r["formats"])}) for r in rows])
        return True

    def _visit(self) -> bool:
        """Nothing left to read in the apps that are awake: one of those that sleep, if it has something unread."""
        now = time.monotonic()
        if now < self._visit_at or now < self._go_on:                # not on a computer with better things to do
            return False
        self._visit_at = now + WAKE_S / 2
        asleep = [a for a in self.awake(True) if a not in self.awake()]
        for thing in self.index.unread(1, asleep) if asleep else ():
            self._visiting, self._visit_at = (thing["app"], now + VISIT_S), now + WAKE_S
            return True
        return False

    def awake(self, asleep: bool = False) -> list[str]:
        """The apps that can be asked without waking any up; with ``asleep`` also those the Hub can wake by asking."""
        if self.materials is None:
            return []
        host, out = self.hub.facet("app_host"), []
        for app in self.materials.registry().declared:
            if not self.materials.status(app)["running"]:
                continue
            owner = self.materials.host(app)
            row = host.row(owner.id) if host is not None and owner is not None and callable(getattr(host, "row", None)) else None
            if asleep or not row or row.get("state") == "loaded" or (app == self._visiting[0] and time.monotonic() < self._visiting[1]):
                out.append(app)
        return out

    def _whole_lists(self) -> bool:
        """Once a day an app with more things than its list shows is asked for all of them."""
        for app in self.awake():
            key = f"listed:{app}"
            if time.time() - float(self.index.meta(key) or 0) < LIST_ALL_S:
                continue
            self._doing = app
            self.index.meta(key, str(time.time()))
            status, body = self.materials.ask(app, f"{fm.THINGS_PATH}?all=1&limit=20000", timeout=60.0)
            rows = body.get("things") if status == 200 and isinstance(body, dict) else None
            if not isinstance(rows, list):
                self.index.meta(key, str(time.time() - LIST_ALL_S + 3600))
                return True
            have = self.index.known("things")
            rows = [r for r in rows if isinstance(r, dict) and fm.parse_uri(r.get("uri")) and fm.is_type(r.get("type"))]
            fresh = [r for r in rows if r["uri"] not in have]
            for start in range(0, len(fresh), 200):
                self.index.put([self._row({**r, "app": app}, "listed") for r in fresh[start:start + 200]])
                if self.closing.wait(0.02):
                    return True
            if not body.get("more"):
                names = {r["uri"] for r in rows}
                self.index.drop([u for u in self.index.known("listed") if u.startswith(f"hoard://{app}/") and u not in names])
            return True
        return False

    def _content(self) -> bool:
        """The content of one thing, asked to its app."""
        found = self.index.unread(1, self.awake() or ["-"])
        if not found:
            return False
        thing = found[0]
        self._doing = thing["app"]
        self.index.skip(thing["uri"])                                # whatever happens with this one, the others go next
        text = self._ask_text(thing)
        if text is not None:
            self.index.read(thing["uri"], thing["revision"], text)
        return True

    def _ask_text(self, thing: dict[str, Any]) -> Optional[str]:
        """The words of a thing; None when its app could not say."""
        formats = thing["formats"].split()
        wanted = [f for f in READABLE if f in formats]
        address = quote(thing["uri"], safe="")
        if wanted:
            status, body = self.materials.ask(thing["app"], f"{fm.MATERIAL_PATH}?uri={address}&type={quote(','.join(wanted), safe=',/')}", timeout=20.0)
            if status == 200 and isinstance(body, dict) and body.get("ok"):
                if isinstance(body.get("text"), str):
                    return body["text"]
                path = body.get("path")
                if path and os.path.isfile(path) and os.path.getsize(path) < 4_000_000:
                    with open(path, encoding="utf-8", errors="replace") as fh:
                        return fh.read()
            elif status is None:
                return None
        if thing["type"].split("/")[0] in COSTLY:
            kept = self.materials.rows("SELECT body FROM previews WHERE uri=?", (thing["uri"],))
            return text_of(json.loads(kept[0]["body"]).get("blocks")) if kept else ""
        status, body = self.materials.ask(thing["app"], f"{fm.PREVIEW_PATH}?uri={address}", timeout=20.0)
        if status == 200 and isinstance(body, dict):
            return text_of(body.get("blocks"))
        return "" if status in (404, 406) else None

    def _seen_previews(self) -> bool:
        """What somebody looked at since: the words of sounds, models and slides come from there."""
        if self.materials is None or time.monotonic() - self._looked_at < 60.0:
            return False
        self._looked_at = time.monotonic()
        last = float(self.index.meta("previews") or 0)
        rows = self.materials.rows("SELECT p.uri, p.body, p.ts, t.type, t.revision FROM previews p JOIN things t ON t.uri=p.uri WHERE p.ts>? ORDER BY p.ts LIMIT 40", (last,))
        for r in rows:
            if r["type"].split("/")[0] in COSTLY:
                said = text_of(json.loads(r["body"]).get("blocks"))
                if said:
                    self.index.read(r["uri"], r["revision"], said)
        if rows:
            self.index.meta("previews", str(rows[-1]["ts"]))
        return bool(rows)

    # -- the memory -----------------------------------------------------------------------------------------------------------------
    def _memory(self) -> bool:
        """What the memory keeps of any app: the newest first the first time, then what is new."""
        now = time.monotonic()
        app = self.hub.get("mopple")
        if now < self._memory_at or app is None or not app.url or self.materials is None or not self.materials.status("mopple")["running"]:
            return False
        host = self.hub.facet("app_host")
        row = host.row("mopple") if host is not None and callable(getattr(host, "row", None)) else None
        if row and row.get("state") != "loaded":
            self._memory_at = now + MEMORY_S
            return False
        self._doing = "mopple"
        if self.index.meta("memory:said") != "1":                       # an index of before kept the cards of the memory as they are written
            self.index.drop(self.index.known("memory"))
            for key, value in (("memory:before", ""), ("memory:after", ""), ("memory:said", "1")):
                self.index.meta(key, value)
        back, news = self.index.meta("memory:before"), self.index.meta("memory:after")
        query = f"after={quote(news, safe='')}" if news else ""
        walking = back != "done"
        if walking:
            query = f"before={quote(back, safe='')}" if back else ""
        status, body = self.materials.ask("mopple", f"/api/store/feed?limit=100&{query}", timeout=30.0)
        if status != 200 or not isinstance(body, dict) or not isinstance(body.get("items"), list):
            self._memory_at = now + (3600.0 if status == 404 else MEMORY_S)
            return False
        self._keep_memory(body["items"])
        if body.get("gone"):
            self.index.drop([u for u in body["gone"] if u in self.index.known("memory")])
        if walking:
            if not news and body.get("newest"):
                self.index.meta("memory:after", str(body["newest"]))
            self.index.meta("memory:before", str(body["next"]) if body.get("more") and body.get("next") else "done")
        else:
            if body.get("next"):
                self.index.meta("memory:after", str(body["next"]))
            if not body.get("more"):
                self._memory_at = now + MEMORY_S
                self._forget_memory()
        return True

    def _forget_memory(self) -> None:
        """Once a week, what the memory no longer has leaves the index."""
        if time.time() - float(self.index.meta("memory:checked") or time.time() - MEMORY_URIS_S / 2) < MEMORY_URIS_S:
            return
        status, body = self.materials.ask("mopple", "/api/store/feed?only=uris", timeout=60.0)
        if status == 200 and isinstance(body, dict) and isinstance(body.get("uris"), list):
            there = set(body["uris"])
            self.index.drop([u for u in self.index.known("memory") if u not in there])
            self.index.meta("memory:checked", str(time.time()))

    def _keep_memory(self, items: list[dict[str, Any]]) -> None:
        kinds, rows, texts = self.materials.registry().kinds, [], []
        for item in items:
            ref = fm.parse_uri(item.get("uri"))
            if ref is None or item.get("kind") in SKIP_KINDS or not str(item.get("title") or item.get("text") or "").strip():
                continue
            known = kinds.get((ref.app, ref.kind)) or {}
            kept = fmem.keeps(item, ref.app)
            if kept is None:
                continue
            title, text = kept[0] or " ".join(kept[1].split())[:90], kept[1]
            type_ = known.get("type") or MEMORY_TYPES.get(str(item.get("kind") or "")) or "text"
            rows.append(self._row({"uri": item["uri"], "app": ref.app, "kind": ref.kind, "type": type_, "title": title, "summary": "",
                                   "project": item.get("project"), "updated": fm.iso(item.get("updated")) or "", "created": fm.iso(item.get("created")) or "",
                                   "revision": str(item.get("revision") or item.get("recorded") or "")}, "memory"))
            texts.append((item["uri"], rows[-1]["revision"], text))
        self.index.put(rows)
        for uri, revision, text in texts:
            self.index.read_if_bare(uri, revision, text)

    # -- meaning --------------------------------------------------------------------------------------------------------------------------
    def _meaning(self) -> bool:
        if not encoder.installed():
            return False
        some = self.index.bare(8)
        if not some:
            self._first_bare = 0.0
            return False
        now = time.monotonic()
        self._first_bare = self._first_bare or now
        loaded = encoder.status()["loaded"]
        if not loaded and len(self.index.bare(64)) < 64 and now - self._first_bare < LATER_S:
            return False
        model = encoder.load()
        if model is None:
            return False
        self._doing = "meaning"
        self.index.use_model(model.id)
        self.index.set_vectors(some, model.encode([t for _, _, t in some], threads=1, batch=8))
        self._last_use = time.monotonic()
        return True

    def _rest(self) -> None:
        """Nothing left to do and nobody searching: the model leaves the memory."""
        if self._last_use and time.monotonic() - max(self._last_use, self._last_search) > IDLE_S:
            self._last_use = 0.0
            encoder.unload()
            self.index.cool()

    def warm(self) -> bool:
        """Have the model and the vectors ready (behind the answer); whether they already are."""
        if not encoder.installed():
            return False
        self._last_use = time.monotonic()
        if encoder.status()["loaded"] and self.index.ready():
            return True
        if self._loading is None or not self._loading.is_alive():
            def bring() -> None:
                try:
                    model = encoder.load()
                    if model is not None:
                        self.index.use_model(model.id)
                        self.index.warm()
                        model.encode(["hola"], kind="query")
                except Exception:  # noqa: BLE001
                    logger.exception("the encoder could not be loaded")
            self._loading = threading.Thread(target=bring, name="find-warm", daemon=True)
            self._loading.start()
        return False

    # -- the question -----------------------------------------------------------------------------------------------------------------------------
    def _names(self) -> tuple[dict[str, list[str]], dict[str, dict[tuple[str, str], str]]]:
        """How apps and kinds of things are called, from the manifests."""
        apps = {a.id: list(dict.fromkeys([a.id, str(a.name).replace("'s Hoard", "").replace("’s Hoard", "").replace(" Hoard", "").strip()])) for a in self.hub.apps}
        kinds: dict[str, dict[tuple[str, str], str]] = {}
        for place, known in (self.materials.registry().kinds if self.materials is not None else {}).items():
            for label in (known.get("label") or {}).values():
                said = fw.words(label)
                for form in (said[0], said[0] + "s", said[0] + "es") if len(said) == 1 else ():
                    kinds.setdefault(form, {})[place] = known["type"]
        return apps, kinds

    def _relations(self) -> dict[str, list[str]]:
        when, held = self._people
        if not when or time.monotonic() - when > 120.0:
            held = self.index.people()
            self._people = (time.monotonic(), held)
        return held

    def find(self, q: Any, *, limit: int = 12, types: Any = (), apps: Any = (), since: str = "", until: str = "", today: Optional[date] = None) -> dict[str, Any]:
        started = time.perf_counter()
        self._last_search = time.monotonic()
        split = lambda v: [x for x in (v.split(",") if isinstance(v, str) else v or ()) if x]  # noqa: E731
        types, apps, today = split(types), split(apps), today or date.today()
        ready = self.warm()
        if not str(q or "").strip() and not (types or apps or since or until):
            return {"ok": True, "q": "", "things": [], "meaning": self._meaning_state(ready), "took_ms": round((time.perf_counter() - started) * 1000, 1)}
        app_names, kinds = self._names()
        asked = fw.read(q, today, apps=app_names, kinds=kinds)
        vector = None
        if ready and asked.meaning and asked.terms:
            model = encoder.load()
            vector = model.encode([asked.meaning], kind="query")[0] if model is not None else None
        got = self.index.search(asked, vector, limit=max(1, min(100, int(limit or 12))), today=today, types=types, apps=apps, since=since, until=until, people=self._relations())
        # Less than this of what was asked, and nothing like it in meaning: a word in common is not an answer.
        got["hits"] = [h for h in got["hits"] if not asked.terms or h["words"] >= FEW or h["meaning"] >= 0.45]
        if asked.terms and got["hits"] and max(max(h["words"], h["meaning"]) for h in got["hits"]) < PART:
            got["hits"] = got["hits"][:3]                               # only a part of what was asked, and in many: the best will do
        things = self._dress(got["hits"])
        return {"ok": True, "q": asked.text, "things": things, "named": self._clear(things) and got["hits"][0]["words"] >= NAMED,
                "understood": self._understood(asked), "meaning": self._meaning_state(ready),
                "took_ms": round((time.perf_counter() - started) * 1000, 1)}

    def memory(self, q: Any, limit: int = 5) -> dict[str, Any]:
        """What only the memory has of ``q``, below what :meth:`find` gives: each thing once, by the name a person knows it by,
        and what is a note of the memory with its text. ``total`` and ``apps`` count all that it holds with those words."""
        text, facet = str(q or "").strip(), self.hub.facet("search")
        if not text or facet is None:
            return {"ok": True, "q": text, "things": [], "memory": "down" if facet is None else "up", "total": 0, "apps": []}
        got = facet.search(text, limit=30, passages=True, options={"scope_mode": "all", "dates": True, "matched_terms": True}, facets=True, sources="memory")
        group = next((g for g in got.get("groups") or [] if g.get("knowledge")), {})
        shown = self.find(text, limit=40)["things"]
        app_names, kinds = self._names()
        names, rows = {a.id: a.name for a in self.hub.apps}, []
        for row in fmem.tell(group.get("results") or [], fw.read(text, date.today(), apps=app_names, kinds=kinds), shown, limit=max(1, min(20, int(limit or 5)))):
            kept = self.materials.rows("SELECT title, kind, type, updated FROM things WHERE uri=?", (row["uri"],)) if self.materials is not None else []
            if row.pop("of", False) and not kept:
                continue                                                # it speaks of something that its app no longer has
            known = (self.materials.registry().kinds.get((row["app"], row["kind"])) if self.materials is not None else None) or {}
            rows.append({**row, **{k: v for k, v in (kept[0] if kept else {}).items() if v}, **({"here": True} if kept else {}), "app_name": names.get(row["app"], ""),
                         "type": (kept[0]["type"] if kept else "") or known.get("type") or MEMORY_TYPES.get(row["kind"]) or "text"})
        return {"ok": bool(got.get("ok")), "q": text, "things": rows, "memory": got.get("memory"), "total": got.get("total"), "apps": (got.get("facets") or {}).get("apps") or [],
                **{k: got[k] for k in ("error", "code") if got.get(k)}}

    def which(self, text: Any, *, types: Any = (), apps: Any = ()) -> dict[str, Any]:
        """The one thing a phrase names («la presentación del consejo»), and whether it is clear or has to be asked."""
        if not str(text or "").strip():
            return {"ok": False, "status": 400, "error": "text is required"}
        found = self.find(text, limit=4, types=types, apps=apps)
        things = found["things"]
        if not things:
            return {"ok": True, "sure": False, "thing": None, "others": [], "understood": found["understood"], "meaning": found["meaning"]}
        return {"ok": True, "sure": self._clear(things), "thing": things[0], "others": things[1:], "understood": found["understood"], "meaning": found["meaning"]}

    @staticmethod
    def _clear(things: list[dict[str, Any]]) -> bool:
        """Whether the first is good enough and none comes close."""
        return bool(things) and things[0]["score"] >= SURE and not any(t["score"] >= things[0]["score"] - NEAR for t in things[1:])

    def embed(self, texts: Any, kind: str = "document") -> dict[str, Any]:
        """Vectors for the apps (``fam_embed`` with ``model="hub"``)."""
        if not isinstance(texts, list) or len(texts) > 256 or not all(isinstance(t, str) for t in texts) or kind not in ("document", "query"):
            return {"ok": False, "status": 400, "error": "texts must be a list of up to 256 strings, and kind document or query"}
        model = encoder.load()
        if model is None:
            return {"ok": False, "status": 503, "reason": "not_installed", "error": "the encoder is not installed: hub_find_index {action: install}"}
        self._last_use = time.monotonic()
        rows = model.encode([t[:20_000] for t in texts], kind=kind, threads=1 if len(texts) < 9 else 2)
        return {"ok": True, "model": model.id, "dim": model.dims, "normalized": True, "vectors": [[round(float(x), 6) for x in row] for row in rows]}

    @staticmethod
    def _meaning_state(ready: bool) -> str:
        """``ready``; ``loading`` (ask again in a second for better results); ``off`` when the model is not installed."""
        return "ready" if ready else "loading" if encoder.installed() else "off"

    def _understood(self, asked: fw.Asked) -> dict[str, Any]:
        names = {a.id: a.name for a in self.hub.apps}
        return {"words": [t.word for t in asked.terms if t.weight >= 0.4], "types": [{"type": t, "label": fm.label_of(t)} for t in asked.types],
                "apps": [{"app": a, "name": names.get(a, a)} for a in asked.apps],
                "when": {"since": asked.when.since.isoformat(), "until": asked.when.until.isoformat(), "said": asked.when.said} if asked.when else None}

    def _dress(self, hits: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Hits as the rows of ``GET /api/things``, each with ``found``: the piece that matches and why it is here."""
        shown: dict[str, dict[str, Any]] = {}
        if hits and self.materials is not None:
            marks = ",".join("?" * len(hits))
            kept = self.materials.rows(f"SELECT uri, app, kind, type, title, summary, updated, created, revision, project_uri, project_title, formats, seen FROM things WHERE uri IN ({marks})",
                                       tuple(h["uri"] for h in hits))
            shown = {r["uri"]: r for r in self.materials._shown(kept)}
        names = {a.id: a.name for a in self.hub.apps}
        registry = self.materials.registry() if self.materials is not None else None
        out = []
        for h in hits:
            row = shown.get(h["uri"])
            if row is None:
                known = (registry.kinds.get((h["app"], h["kind"])) if registry else None) or {}
                state = self.materials.status(h["app"]) if self.materials is not None and h["app"] in names else {"running": False, "can_start": False}
                row = {"uri": h["uri"], "app": h["app"], "app_name": names.get(h["app"], h["app"]), "kind": h["kind"], "type": h["type"],
                       "type_label": known.get("label") or fm.label_of(h["type"]), "title": h["title"], "summary": h["summary"], "updated": h["updated"] or None,
                       "created": h["created"] or None, "revision": h["revision"], "project": {"uri": "", "title": h["project"]} if h["project"] else None,
                       "formats": h["formats"].split(), "running": state["running"], "can_start": state["can_start"], "seen": None, "aspect": None, "stale": 0, "made_from": None}
            piece = h["shown"]
            out.append({**row, "found": {"text": piece["text"] if piece else "", "marks": piece["marks"] if piece else [], "at": piece["at"] if piece else None,
                                         "before": bool(piece and piece["before"]), "after": bool(piece and piece["after"]),
                                         "by": [w for w, on in (("words", h["words"] >= 0.2), ("meaning", h["meaning"] >= 0.45)) if on]},
                        "score": h["score"], **({"memory": True} if h["source"] == "memory" else {})})
        return out

    # -- how it is ---------------------------------------------------------------------------------------------------------------------------------
    def status(self) -> dict[str, Any]:
        counts, awake = self.index.counts(), set(self.awake())
        counts["unread_stopped"] = sum(n for app, n in self.index.unread_by_app().items() if app not in awake)      # they wait for their app
        model = encoder.status()
        return {"ok": True, **counts, "doing": self._doing, "paused": self.paused, "meaning": {**model, **({"installing": self._installing} if self._installing else {})},
                "bytes": sum(os.path.getsize(self.index.path + s) for s in ("", "-wal") if os.path.exists(self.index.path + s))}

    def act(self, action: str) -> dict[str, Any]:
        if action in ("pause", "go"):
            self.paused = action == "pause"
            self.index.meta("paused", "1" if self.paused else "0")
            self._wake.set()
        elif action == "rebuild":
            self.index.clear()
            self._reconcile = True
            self._wake.set()
        elif action == "install":
            if not self._installing.get("on"):
                self._installing = {"on": True, "doing": ""}

                def run() -> None:
                    done = encoder.install(say=lambda t: self._installing.update(doing=t))
                    self._installing = {} if done["ok"] else {"on": False, "error": done["error"]}
                    self._wake.set()
                threading.Thread(target=run, name="find-install", daemon=True).start()
        elif action:
            return {"ok": False, "status": 400, "error": "action must be install, pause, go or rebuild"}
        return self.status()

    # -- HTTP and tools ------------------------------------------------------------------------------------------------------------------------------
    def get(self, req: Request) -> Optional[Any]:
        if req.path not in ("/api/find", "/api/find/status", "/api/find/memory"):
            return None
        denied = deny_anonymous(req)
        if denied:
            return denied
        if req.path == "/api/find/status":
            return self.status()
        if req.path == "/api/find/memory":
            return self.memory(req.q("q") or "", limit=req.q_int("limit", 5))
        return self.find(req.q("q") or "", limit=req.q_int("limit", 12), types=req.q("type") or "", apps=req.q("app") or "", since=req.q("since") or "", until=req.q("until") or "")

    def post(self, req: Request) -> Optional[Any]:
        if req.path not in ("/api/find", "/api/find/index", "/api/find/picked", "/api/find/which", "/api/embed"):
            return None
        denied = deny_anonymous(req)
        if denied:
            return denied
        body = req.body if isinstance(req.body, dict) else {}
        if req.path == "/api/find/index":
            return self.act(str(body.get("action") or ""))
        if req.path == "/api/embed":
            return self.embed(body.get("texts"), str(body.get("kind") or "document"))
        if req.path == "/api/find/which":
            return self.which(body.get("text"), types=body.get("types") or "", apps=body.get("apps") or "")
        if req.path == "/api/find/picked":
            self.index.picked(str(body.get("q") or ""), str(body.get("uri") or ""))
            return {"ok": True}
        return self.find(body.get("q") or "", limit=body.get("limit") or 12, types=body.get("type") or body.get("types") or "", apps=body.get("app") or body.get("apps") or "",
                         since=str(body.get("since") or ""), until=str(body.get("until") or ""))

    @classmethod
    def tools(cls) -> list[dict[str, Any]]:
        text, several = {"type": "string"}, {"type": "array", "items": {"type": "string"}}
        return [{
            "name": "hub_find",
            "description": "Find anything of the person in any app, also stopped ones, from words said any way / encontrar cualquier cosa.\nUnderstands dates («en otoño», «hace dos "
                           "semanas»), people, types («el pdf», «la foto») and apps, slips and other words for the same. Each result is a thing with its address (uri), type, date, the "
                           "passage that matches (found.text) and what it can be exported as: look at it with hub_thing_preview, turn it into something else with hub_convert. Use it "
                           "first to locate something; hub_search reads the whole memory with exact options. Keywords: busca, dónde está, encuentra, aquel documento.",
            "inputSchema": {"type": "object", "properties": {
                "q": {"type": "string", "description": "What the person would say: «el pdf del seguro que me mandaron en otoño»."},
                "limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 8},
                "types": {**several, "description": "Only these types (document, image, mesh, text...)."}, "apps": {**several, "description": "Only these apps (ids)."},
                "since": {**text, "description": "Only from this day (ISO)."}, "until": {**text, "description": "Only up to this day (ISO)."},
                "memory": {"type": "boolean", "description": "Also what only the memory has with those words, apart, in «memory»."}},
                "required": ["q"], "additionalProperties": False},
            "annotations": {"readOnlyHint": True},
        }, {
            "name": "hub_find_index",
            "description": "How the index of hub_find is (things, passages still to read, model of meaning), and install (the model of meaning, 160 MB once), pause, go or rebuild it "
                           "/ el índice de búsqueda.",
            "inputSchema": {"type": "object", "properties": {"action": {"type": "string", "enum": ["install", "pause", "go", "rebuild"]}}, "additionalProperties": False},
        }]

    def handlers(self) -> dict[str, Any]:
        def hub_find(a: dict[str, Any]) -> dict[str, Any]:
            if encoder.installed() and not self.warm() and self._loading is not None:
                self._loading.join(6.0)                                # an agent can wait a second for the better answer
            found = self.find(a.get("q"), limit=a.get("limit") or 8, types=a.get("types"), apps=a.get("apps"), since=a.get("since") or "", until=a.get("until") or "")
            keep = ("uri", "app", "kind", "type", "title", "summary", "updated", "project", "formats", "running", "memory")
            found["things"] = [{**{k: t[k] for k in keep if t.get(k) not in (None, "", [])}, **({"found": t["found"]["text"]} if t["found"]["text"] else {})} for t in found["things"]]
            if a.get("memory"):
                found["memory"] = [{**{k: t[k] for k in ("uri", "app", "title", "updated") if t.get(k)}, "found": t["found"]["text"]} for t in self.memory(a.get("q"))["things"]]
            return found
        return {"hub_find": hub_find, "hub_find_index": lambda a: self.act(str(a.get("action") or "")) if a.get("action") else self.status()}


__all__ = ["FindFacet", "text_of"]

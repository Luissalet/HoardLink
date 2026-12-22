"""What the house can do today that it could not do yesterday.

Two sources, one list. What the apps **declare** is compared with what they declared before: an ability whose key was not
known is new. The first time there is nothing to compare with, so the manifests of a day ago are read from the git history
of each app (an app without history starts from what it says now). What is worth telling in a person's words comes from the
apps themselves (``x-family.news``), from the notes shipped with the Hub (``_data/news.json``) and from any agent
(``hub_news_add``); such a sentence stands for the ability it names, so nothing is told twice.

Five or six are shown, the ones that touch what the person has and uses. What has been looked at makes way.
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Optional
from urllib.parse import quote

from .. import fam_materials as fm
from .can_plans import Ability, Catalogue, add_words, goal_of, tells_itself
from .find_words import low
from .materials_graph import Registry
from .repos import run_git

logger = logging.getLogger("hoard_hub.can")

STAY_S = 3 * 3600.0          # what has just been looked at stays this long in its own page
DAYS = 14                  # how long something is new
BEFORE_S = 86400.0         # the first time, against what was declared a day ago
SHOWN = 6
SHIPPED = Path(__file__).resolve().parent.parent / "_data" / "news.json"


def _both(value: Any) -> Optional[dict[str, str]]:
    if isinstance(value, str) and value.strip():
        return {"es": value.strip()[:240], "en": value.strip()[:240]}
    if isinstance(value, dict) and (value.get("es") or value.get("en")):
        return {"es": str(value.get("es") or value.get("en"))[:240], "en": str(value.get("en") or value.get("es"))[:240]}
    return None


def read_notes(rows: Any, app: str = "") -> list[dict[str, Any]]:
    """The notes of a manifest, or of the shipped file, in one shape; what does not say anything is left out."""
    out = []
    for row in rows if isinstance(rows, list) else []:
        says = _both(row.get("says")) if isinstance(row, dict) else None
        if says is None or not (row.get("app") or app):
            continue
        out.append({"id": f"{row.get('app') or app}:{row.get('id') or low(says['es'])[:40]}", "app": str(row.get("app") or app), "says": says, "since": str(row.get("since") or ""),
                    "try": row.get("try") if isinstance(row.get("try"), dict) else {}, "words": str(row.get("words") or ""), "image": str(row.get("image") or ""), "goal": str(row.get("goal") or ""), "makes": str(row.get("makes") or ""), "does": _both(row.get("does")),
                    "needs_apps": [str(a) for a in row.get("apps") or []], "weight": float(row.get("weight") or 0.0)})
    return out


def as_abilities(notes: Iterable[dict[str, Any]], names: Iterable[str]) -> list[Ability]:
    """What the sentences of the apps open, or ask for, is something that can be done like any other, also when it is not
    new any more: «jugar mi novela» opens the page where it is played, with his novel in it."""
    out, here = [], {*names, "hub", "faustus"}
    for note in notes:
        way = note["try"]
        if way.get("tool") or not (way.get("open") or _both(way.get("ask"))) or note["app"] not in here or any(a not in here for a in note["needs_apps"]):
            continue
        bag: dict[str, float] = {}
        add_words(bag, f"{note['words']} {note.get('makes') or ''}", 0.9)
        makes: dict[str, float] = {}
        add_words(makes, note.get("makes"), 1.0)
        does = note.get("does") or note["says"]
        add_words(bag, " ".join(note["says"].values()), 0.9)
        add_words(bag, " ".join(does.values()), 1.0)
        add_words(bag, " ".join((_both(way.get("ask")) or {}).values()), 0.9)
        out.append(Ability("place:" + note["id"], note["app"], does, "place", note.get("goal") or goal_of(does["es"], ""), words=bag,
                           extra={"note": note, "with": str(way.get("with") or ""), "makes": makes}))
    return out


class News:
    def __init__(self, can: Any):
        self.can = can
        can._db.executescript("""
            CREATE TABLE IF NOT EXISTS known (key TEXT PRIMARY KEY, app TEXT NOT NULL, first REAL NOT NULL, base INTEGER NOT NULL DEFAULT 0);
            CREATE TABLE IF NOT EXISTS seen (id TEXT PRIMARY KEY, at REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS told (id TEXT PRIMARY KEY, body TEXT NOT NULL, at REAL NOT NULL);
        """)

    # -- comparing ----------------------------------------------------------------------------------------------------------------
    def compare(self, cat: Catalogue) -> int:
        """Write down what is declared now that was not. How many are new."""
        known = {key: app for key, app in self.can._rows("SELECT key, app FROM known")}
        apps_known, now = set(known.values()), time.time()
        fresh = [a for a in cat.order if a.source in ("material", "facet", "procedure") and a.key not in known]
        if not fresh:
            return 0
        before = {app: self._before(app) for app in {a.app for a in fresh} if app not in apps_known}
        count = 0
        for ability in fresh:
            old = before.get(ability.app)
            # An app met for the first time and without a past to look at brings no news: everything in it would be.
            base = ability.app in before and (old is None or ability.key in old)
            count += not base
            self.can._write("INSERT OR IGNORE INTO known(key, app, first, base) VALUES(?,?,?,?)", (ability.key, ability.app, now, int(base)))
        return count

    def _before(self, app_id: str) -> Optional[set[str]]:
        """The keys an app declared a day ago, from its git history; None when it has none."""
        app = self.can.hub.get(app_id)
        if app is None or not app.manifest_path:
            return None
        folder, name = os.path.split(app.manifest_path)
        moment = datetime.fromtimestamp(time.time() - BEFORE_S).strftime("%Y-%m-%d %H:%M:%S")
        found = run_git(folder, "rev-list", "-1", f"--before={moment}", "HEAD", timeout=15)
        commit = (found.out or "").strip() if found.ok else ""
        if not commit:
            return None
        shown = run_git(folder, "show", f"{commit}:./{name}", timeout=15)
        if not shown.ok:
            return None
        try:
            old = json.loads((shown.out or "").lstrip("\ufeff"))
        except ValueError:
            return None
        family = old.get("x-family") if isinstance(old, dict) else None
        return set(Catalogue(Registry([{"id": app_id, "name": app_id, "family": family or {}}])).abilities)

    # -- telling ------------------------------------------------------------------------------------------------------------------
    def add(self, args: dict[str, Any]) -> dict[str, Any]:
        rows = read_notes([{**args, "app": args.get("app") or "hub", "since": args.get("since") or datetime.now().strftime("%Y-%m-%d")}])
        if not rows:
            return {"ok": False, "error": "says is required: a sentence of what can be done today"}
        self.can._write("INSERT OR REPLACE INTO told(id, body, at) VALUES(?,?,?)", (rows[0]["id"], json.dumps(rows[0], ensure_ascii=False), time.time()))
        return {"ok": True, "id": rows[0]["id"]}

    def _notes(self) -> list[dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        try:
            shipped = read_notes(json.loads(SHIPPED.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            shipped = []
        for app in self.can.hub.apps:
            for note in read_notes((app.family or {}).get("news"), app.id):
                out[note["id"]] = note
        for note in shipped:
            out[note["id"]] = note
        for (body,) in self.can._rows("SELECT body FROM told"):
            note = json.loads(body)
            out[note["id"]] = note
        return list(out.values())

    @staticmethod
    def _age(since: str) -> Optional[float]:
        try:
            return time.time() - datetime.fromisoformat(since).timestamp()
        except ValueError:
            return None

    def _ability(self, cat: Catalogue, note: dict[str, Any]) -> Optional[Ability]:
        """The ability a note is about: by the tool it tries."""
        tool, app = str(note["try"].get("tool") or ""), str(note["try"].get("app") or note["app"])
        return next((a for a in cat.order if tool and a.app == app and (a.tool == tool or a.key == f"{app}:{tool}")), None)

    def rows(self, *, q: str = "", all_: bool = False, limit: int = SHOWN, stay: bool = False) -> dict[str, Any]:
        """What is new, what touches the person first. ``all_`` brings what has been looked at too; ``q`` searches; ``stay``
        keeps for a while what has just been looked at, so it is still there when coming back to try it."""
        cat = self.can.catalogue()
        self.compare(cat)
        seen = dict(self.can._rows("SELECT id, at FROM seen"))
        names, items, told = cat.reg.names, [], set()
        for note in self._notes():
            age = self._age(note["since"])
            if note["app"] not in names and note["app"] not in ("hub", "faustus") or any(a not in names for a in note["needs_apps"]):
                continue
            if age is not None and age > (DAYS + 1) * 86400 and not all_:
                continue
            ability = self._ability(cat, note)
            if note["try"].get("tool") and ability is None:
                continue                                              # what it tells is not there: better nothing than a promise
            if ability is not None:
                told.add(ability.key)
            items.append(self._item(cat, note["id"], note["app"], note["says"], ability, note, 3.0 + note["weight"]))
        horizon = time.time() - DAYS * 86400
        for key, first in self.can._rows("SELECT key, first FROM known WHERE base=0 AND first>?", (horizon,)):
            ability = cat.abilities.get(key)
            if ability is not None and key not in told:
                items.append(self._item(cat, key, ability.app, ability.does, ability, None, 0.0, first))
        if q:
            items = self._matching(q, items)
        total, unseen = len(items), [i for i in items if i["id"] not in seen]
        for item in items:
            item["seen"] = item["id"] in seen
        lately = time.time() - STAY_S
        shown = [i for i in items if i["id"] not in seen or stay and seen[i["id"]] > lately]
        pool = items if all_ or q else [i for i in shown if i["told"] or tells_itself(i["_ability"])]
        if stay and not q and not all_:                               # those come first, in the place they had
            for item in pool:
                item["_score"] += 10.0 * item["seen"]
        if not q:
            self._affinity(cat, pool)
            pool.sort(key=lambda i: (-i["_score"], i["id"]))
        used: set[str] = set()
        if all_ or q:
            chosen = pool[:max(1, limit)]
            for item in chosen:
                self._ready(cat, item, used)
        else:                                                         # in sight, only what he can try with something of his; the rest is found by searching
            chosen, left = [], list(pool)
            while left and len(chosen) < limit:
                batch = self._varied(left, limit - len(chosen), chosen)
                left = [i for i in left if i not in batch]
                for item in batch:
                    self._ready(cat, item, used)
                    if item["example"] is not None:
                        chosen.append(item)
        for item in items:
            for private in ("_score", "_ability", "_note"):
                item.pop(private, None)
        return {"ok": True, "news": chosen, "total": total, "unseen": len(unseen), "more": max(0, len(pool) - len(chosen))}

    def _item(self, cat: Catalogue, id_: str, app: str, says: dict[str, str], ability: Optional[Ability], note: Optional[dict[str, Any]], score: float, first: float = 0.0) -> dict[str, Any]:
        return {"id": id_, "app": app, "app_name": cat.reg.names.get(app, app.title()), "says": says, "goal": (note or {}).get("goal") or (ability.goal if ability else goal_of(says["es"], "")), "told": note is not None,
                "since": note["since"] if note else fm.iso(first), "image": (note or {}).get("image") or None, "_score": score, "_ability": ability, "_note": note}

    def _affinity(self, cat: Catalogue, items: Iterable[dict[str, Any]]) -> None:
        """What a person has a lot of, has touched lately and has already used weighs more."""
        recent = fm.iso(time.time() - 45 * 86400) or ""
        rows = self.can.materials.rows("SELECT app, type, count(*) AS n, sum(updated>?) AS late FROM things GROUP BY app, type", (recent,))
        kinds: dict[str, float] = {}
        apps: dict[str, float] = {}
        for r in rows:
            much = min(1.0, (r["n"] or 0) / 20.0) * 0.5 + min(1.0, (r["late"] or 0) / 8.0)
            base = fm.split_type(r["type"])[0]
            kinds[base] = max(kinds.get(base, 0.0), much)
            apps[r["app"]] = max(apps.get(r["app"], 0.0), much)
        for item in items:
            ability = item["_ability"]
            if ability is not None and ability.entry is not None:
                if ability.extra["side"] == "delivers":
                    touches = apps.get(ability.app, 0.0)
                else:
                    touches = max([kinds.get(fm.split_type(t)[0], 0.0) for t in ability.entry["types"]] or [0.0])
                    if len(ability.entry["types"]) > 8:
                        touches *= 0.5                                # what takes anything touches nobody in particular
                item["_score"] += touches + 0.4 * apps.get(ability.app, 0.0) - (0.35 if ability.goal == "keep" else 0.0) - (0.3 if ability.entry["into"] else 0.0) \
                    - (1.2 if ability.extra.get("far") else 0.0)
            else:
                item["_score"] += 0.6 * apps.get(item["app"], 0.5)

    @staticmethod
    def _varied(items: list[dict[str, Any]], limit: int, before: Iterable[dict[str, Any]] = ()) -> list[dict[str, Any]]:
        """No more than two of the same app or for the same end, while there is something else to tell."""
        out: list[dict[str, Any]] = []
        apps, goals = Counter(i["app"] for i in before), Counter(i["goal"] for i in before)
        for item in items:
            if len(out) >= limit:
                break
            if apps.get(item["app"], 0) >= 2 or goals.get(item["goal"], 0) >= 2:
                continue
            out.append(item)
            apps[item["app"]] = apps.get(item["app"], 0) + 1
            goals[item["goal"]] = goals.get(item["goal"], 0) + 1
        return out + [i for i in items if i not in out][:max(0, limit - len(out))]

    @staticmethod
    def _matching(q: str, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        from .can_plans import read
        asked, out = read(q), []
        for item in items:
            bag: dict[str, float] = {}
            add_words(bag, " ".join(item["says"].values()), 1.0)
            add_words(bag, (item["_note"] or {}).get("words"), 0.9)
            add_words(bag, item["app_name"], 0.8)
            score = sum(Catalogue.answers(bag, asked)) / max(1, len(asked.terms))
            if score >= 0.5:
                out.append((score, item))
                item["match"] = round(min(1.0, score), 2)
        return [i for _, i in sorted(out, key=lambda r: -r[0])]

    def _ready(self, cat: Catalogue, item: dict[str, Any], used: set[str]) -> None:
        """Put one of the person's things in it, so it can be tried where it is told; not the same one in every line."""
        ability, note = item["_ability"], item["_note"] or {"id": item["id"], "app": item["app"], "try": {}}
        item["example"] = None
        if ability is not None and ability.entry is not None:
            item["example"] = self.can.example(cat, ability, note["try"].get("args") or {}, str(note["try"].get("with") or ""), used)
            if item["example"] is not None and item["example"]["with"]:
                used.add(item["example"]["with"]["uri"])
            return
        his = self.can.latest([str(note["try"]["with"])], 6) if note["try"].get("with") else []      # one of his, to open it there or to ask about it
        item["example"] = self.leads(cat, note, his)

    @staticmethod
    def _spot(app: str, path: str, card: Optional[dict[str, Any]], said: str = "") -> dict[str, str]:
        """Where a note opens with a thing of his in it, or with what he ``said``: a page of its app, or an address its app knows how to reach."""
        path = path.replace("$said", quote(said, safe="")) if said else re.sub(r"[?&][\w-]+=\$said", "", path)
        path = path[1:] if app == "hub" and path.startswith("/#") else path
        at = fm.parse_uri(card["uri"]) if card else None
        if at is None and "$" in path or not path.startswith(("hoard://", "$uri", "/", "#")):
            return {}
        inside = path.startswith(("hoard://", "$uri"))
        if at is not None:
            path = path.replace("$id", at.id if inside else quote(at.id, safe="")).replace("$uri", card["uri"] if inside else quote(card["uri"], safe=""))
        return {"path": "", "uri": path} if inside else {"path": path}

    def leads(self, cat: Catalogue, note: dict[str, Any], his: list[dict[str, Any]], said: str = "") -> Optional[dict[str, Any]]:
        """What a note opens or asks for, with the first of ``his`` things in it and the others at hand."""
        cards = [self.can.card(cat, t) for t in his]
        card, path, ask = cards[0] if cards else None, str(note["try"].get("open") or ""), _both(note["try"].get("ask"))
        out: dict[str, Any] = {"key": "place:" + str(note["id"]), "with": card}
        if spot := self._spot(note["app"], path, card, said):
            out.update(act="open", app=note["app"], **spot)
            if len(cards) > 1 and "$" in path.replace("$said", ""):
                out.update(others=cards[1:], places={c["uri"]: s.get("uri") or s["path"] for c in cards if (s := self._spot(note["app"], path, c, said))})
            return out
        if ask:
            return {**out, "act": "ask", "text": ask}
        return {**out, "act": "open", "app": card["app"], "path": "", "uri": card["uri"]} if card and not path else None

    def mark(self, ids: Any) -> dict[str, Any]:
        for id_ in ids if isinstance(ids, list) else [ids]:
            if isinstance(id_, str) and re.fullmatch(r"[^\s].{0,300}", id_):
                self.can._write("INSERT OR IGNORE INTO seen(id, at) VALUES(?,?)", (id_, time.time()))
        return {"ok": True}


__all__ = ["News", "as_abilities", "read_notes"]

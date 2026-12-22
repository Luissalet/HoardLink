"""One world for every app (facet ``world``): a character, a place or an object with everything made from it.

The list of things, the conversions and what came from what are of :mod:`materials`; this facet reads them through the
**traits** and the **moments** of the story of the origin (:mod:`hoard_link.fam_world`, contract in
``docs/commons/world.md``):

* ``GET /api/world?uri=`` a character with its stages, what every app has made of it, what has been left behind and why, and
  what could still be made; ``?made=`` the same seen from a result; ``?of=`` what came out of a thing, one step down. These
  two answer for any thing, also one without traits: then the whole origin counts and there are no moments;
* ``GET /api/world/things`` the characters, places and objects to choose from;
* ``POST /api/world/redo`` makes a result again, of the world or not, or makes it for another moment. The new one arrives as an **offer** beside the
  old one, and ``/decide`` keeps one of them; ``/accept`` says that the old one is right as it is; ``/moment`` says which moment
  of the story it stands for; ``/made`` records what an app made by itself.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from typing import Any, Optional

from .. import fam_materials as fm
from .. import fam_world as fw
from .facets import Facet, Request, deny_anonymous
from .materials import file_revision

logger = logging.getLogger("hoard_hub.world")

#: What is worth offering to make of a character, a place or an object.
MAKES = ("image", "character", "voice", "audio", "mesh", "video", "game", "design", "place")
#: How far down it looks: the portrait made from the cast member made from the character.
DEPTH = 3
#: Why a result of something without traits has been left behind.
CHANGED = {"part": "", "trait": "", "now": None, "text": {"es": "Ha cambiado desde entonces", "en": "It has changed since then"}}


class WorldFacet(Facet):
    id = "world"

    def __init__(self, hub: Any):
        super().__init__(hub)
        self._lock = threading.RLock()

    @property
    def mat(self) -> Any:
        found = self.hub.facet("materials")
        if found is None:
            raise RuntimeError("the materials of the family are not available")
        return found

    # -- reading ------------------------------------------------------------------------------------------------------------
    @staticmethod
    def stages(row: Optional[dict[str, Any]]) -> list[dict[str, Any]]:
        try:
            return fw.clean_stages(json.loads((row or {}).get("traits") or "null"))
        except ValueError:
            return []

    def snapshot(self, row: dict[str, Any], at: str = "") -> tuple[Optional[dict[str, Any]], dict[str, dict[str, str]]]:
        """``(moment, values)`` of a thing at a moment. A chapter where nothing changes is no stage of its own: its app is asked
        where it falls."""
        stages = self.stages(row)
        if not at:
            return None, fw.values_at(stages)
        moment = fw.moment_of(stages, at)
        if moment is None:
            got = self.mat.take(f"{row['uri']}#at:{at}", f"{str(row['type']).split('/')[0]}/json,data/json")
            said = (got.get("json") or {}).get("at") if got.get("ok") and isinstance(got.get("json"), dict) else None
            moment = fw.moment_of(stages, said) if isinstance(said, dict) else None
        if moment is None:
            raise ValueError(f"there is no moment {at!r} in {row['title']}")
        return moment, fw.values_at(stages, moment)

    def _judged(self, m: dict[str, Any], stages: list[dict[str, Any]], reads: Optional[list[str]] = None) -> dict[str, Any]:
        used = fw.clean_part_values(json.loads(m["used"] or "{}"))
        at = json.loads(m["source_at"]) if m.get("source_at") else None
        return fw.judge(stages, used, reads or json.loads(m["reads"] or "[]") or list(fw.PARTS), at)

    def _row(self, m: dict[str, Any], stages: list[dict[str, Any]], *, via: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        """One result. ``via`` is the result it was made from in its turn: it stands and falls with it."""
        base = via or m
        reads = json.loads(m["reads"] or "[]") if m["reads"] and not via else fw.reads_for(m["result_type"])
        if via:
            known = json.loads(base["reads"] or "[]") or fw.PARTS
            reads = [p for p in reads if p in known]
        judged = self._judged(base, stages, reads)
        shown = self.mat.made_row(m)
        moment = fw.moment_of(stages, json.loads(base["source_at"])) if base.get("source_at") else None
        return {"id": m["id"], "result": shown["result"], "source": shown["source"], "type": m["result_type"].split("/")[0], "at": moment, "reads": reads,
                "state": judged["state"], "why": judged["why"], "until": judged["until"], "edited": shown["edited"],
                "can_redo": not via and (shown["can_redo"] or bool(json.loads(m["options"] or "{}").get("to"))), "made_at": shown["made_at"], "route": m["route"],
                "via": {"id": via["id"], "title": via["result_title"], "uri": via["result_uri"] or None} if via else None, "offer": None}

    def _plain(self, m: dict[str, Any]) -> dict[str, Any]:
        """One result of something without traits: the whole origin counts."""
        shown = self.mat.made_row(m)
        late = shown["outdated"]
        return {"id": m["id"], "result": shown["result"], "source": shown["source"], "type": m["result_type"].split("/")[0], "at": None, "reads": [], "state": "old" if late else "ok",
                "why": [dict(CHANGED)] if late else [], "until": None, "edited": shown["edited"], "can_redo": shown["can_redo"], "made_at": shown["made_at"], "route": m["route"],
                "via": None, "offer": None}

    def _offer(self, m: dict[str, Any]) -> Optional[dict[str, Any]]:
        """The newer one that waits beside a result."""
        found = next(iter(self.mat.made("m.offers=? AND m.offer='pending'", (m["id"],))), None)
        return self._plain(found) if found else None

    def _made(self, uri: str, stages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        direct = [m for m in self.mat.made("m.source_uri=? AND m.whole=1 AND m.replaced_by IS NULL AND m.offer<>'discarded'", (uri,)) if m["used"]]
        rows = [self._row(m, stages) for m in direct if m["offer"] != "pending"]
        by_id = {r["id"]: r for r in rows}
        for m in direct:                                                  # an offer hangs from the one it would replace
            if m["offer"] == "pending":
                one = self._row(m, stages)
                if m["offers"] in by_id:
                    by_id[m["offers"]]["offer"] = by_id[m["offers"]]["offer"] or one
                else:
                    rows.append(one)
        seen = {uri, *(m["result_uri"] for m in direct)}
        level = [(m, m) for m in direct if m["result_uri"] and m["offer"] != "pending"]
        for _ in range(DEPTH - 1):
            below = []
            for parent, root in level:
                for m in self.mat.made("m.source_uri=? AND m.into_uri<>m.result_uri AND m.replaced_by IS NULL AND m.offer IN ('', 'kept')", (parent["result_uri"],)):
                    key = m["result_uri"] or m["result_path"]
                    if key and key not in seen:
                        seen.add(key)
                        rows.append(self._row(m, stages, via=root))
                        if m["result_uri"]:
                            below.append((m, root))
            level = below
        rows = [r for r in rows if not r["result"]["gone"]]
        self._cover(rows)
        return rows

    @staticmethod
    def _cover(rows: list[dict[str, Any]]) -> None:
        """A portrait that is right until chapter 3 lacks nothing when there is another from chapter 3 on."""
        def slot(r: dict[str, Any]) -> tuple[str, str]:
            return r["result"]["app"] or "", r["type"]
        for r in rows:
            if r["state"] != "until":
                continue
            other = next((o for o in rows if o is not r and slot(o) == slot(r) and o["state"] != "old"
                          and (o["at"] is None or o["at"]["order"] >= r["until"]["order"])), None)
            if other:
                r["state"], r["next"] = "ok", {"id": other["id"], "at": other["at"], "from": r["until"]}

    def one(self, uri: str) -> dict[str, Any]:
        plain, at = fw.split_moment(uri)
        row = self.mat.look(plain, fresh=True)
        if row is None:
            return {"ok": False, "status": 404, "reason": "not_found", "error": "no app has that thing"}
        stages = self.stages(row)
        thing = self.mat._shown([row])[0]
        thing["stages"] = fw.stage_changes(stages)
        made = self._made(row["uri"], stages) if stages else []
        behind = sum(r["state"] in ("old", "until") for r in made)
        return {"ok": True, "thing": thing, "parts": fw.PART_LABELS, "made": made, "behind": behind, "can_make": self._can_make(row, made), "at": at or None}

    def _can_make(self, row: dict[str, Any], made: list[dict[str, Any]]) -> list[dict[str, Any]]:
        try:
            # from the card itself: a reading or a video of its text says nothing of who they are
            cards = (f">{str(row['type']).split('/')[0]}/json>", ">data/json>")
            routes = [r for r in self.mat.routes(uri=row["uri"], limit=60).get("routes") or [] if any(card in r["id"] for card in cards)]
        except Exception:  # noqa: BLE001 - what there is matters more than what there could be
            logger.exception("could not work out what can be made of %s", row["uri"])
            return []
        have = {(r["result"]["app"], r["type"]) for r in made}
        own = str(row["type"]).split("/")[0]
        own = own if own in ("character", "place") else "item"                 # an object is a card of another kind in its app
        out, taken = [], set()
        for r in routes:
            kind = str(r.get("to_type") or r.get("to") or "").split("/")[0]
            if kind not in MAKES or (r["app"], kind) in taken:
                continue
            taken.add((r["app"], kind))
            # a place in somebody's cast is still a place
            label = fm.label_of(own) if kind == "character" and own != "character" else r.get("to_label") or fm.label_of(kind)
            out.append({"route": r["id"], "to": f"{r['app']}/{kind}", "type": kind, "label": label, "app": r["app"], "app_name": r["app_name"],
                        "does": r["does"], "time": r["time"], "needs": r["needs"], "asks": r["asks"], "ready": r["ready"], "starts": r["starts"], "have": (r["app"], kind) in have})
        return out[:12]

    def made_of(self, uri: str) -> dict[str, Any]:
        """What came out of a thing, one step down, whatever the thing is: each with its state and the newer one beside it."""
        row = self.mat.look(fw.split_moment(uri)[0])
        stages, rows, newer, seen = self.stages(row), [], [], set()
        for m in self.mat.made("m.source_uri=? AND m.into_uri<>m.result_uri AND m.replaced_by IS NULL AND m.offer<>'discarded'", (row["uri"] if row else uri,)):
            key = m["result_uri"] or m["result_path"]
            if m["offer"] == "pending":
                newer.append(m)
            elif key and key not in seen:                                  # a thing that shows this one is not made of it
                seen.add(key)
                rows.append(self._row(m, stages) if m["used"] and stages else self._plain(m))
        rows = [r for r in rows if not r["result"]["gone"]]
        for m in newer:
            old = next((r for r in rows if r["id"] == m["offers"]), None)
            if old is None:
                rows.insert(0, {**self._plain(m), "is_offer": True})
            elif old["offer"] is None:
                old["offer"] = self._plain(m)
        self._cover(rows)
        return {"ok": True, "uri": row["uri"] if row else uri, "made": rows, "behind": sum(r["state"] in ("old", "until") and not r["offer"] for r in rows)}

    def from_made(self, uri: str) -> dict[str, Any]:
        """What a result came from: the thing of the world, however many steps up, or else its own origin."""
        row = self.mat.look(uri)
        at, chain, seen = (row["uri"] if row else uri), [], set()
        for _ in range(DEPTH + 1):
            found = next((m for m in self.mat.made("m.result_uri=? AND m.into_uri<>m.result_uri AND m.offer<>'discarded'", (at,)) if m["source_uri"] or m["source_path"]), None)
            if found is None or found["id"] in seen:
                break
            seen.add(found["id"])
            chain.append(found)
            if found["used"] or not found["source_uri"]:
                break
            at = found["source_uri"]
        if not chain:
            return {"ok": True, "from": None}
        root, last = chain[-1], chain[0]
        if not root["used"]:                                               # nothing of the world above it
            root = last
        source = (self.mat.look(root["source_uri"]) if root["source_uri"] else None) or {}
        stages = self.stages(source) if root["used"] else []
        mine = next((r for r in self._made(root["source_uri"], stages) if r["id"] == last["id"]), None) if stages else None
        if not root["used"]:
            mine = {**self._plain(last), "offer": self._offer(last)}
        elif mine is None:
            mine = self._row(last, stages, via=root if root is not last else None)
        if last["replaced_by"]:                                           # another was kept instead: that is what there is to say
            newer = next(iter(self.mat.made("m.id=?", (last["replaced_by"],))), None)
            mine.update(state="replaced", why=[], until=None, can_redo=False, next=self.mat.made_row(newer)["result"] if newer else None)
        path = root["source_path"] or None
        return {"ok": True, "from": {"uri": root["source_uri"] or None, "path": path, "title": source.get("title") or root["source_title"] or os.path.basename(path or ""),
                                     "app": source.get("app") or "", "type": source.get("type") or ("character" if root["used"] else "document"),
                                     "at": mine["at"], "project": source.get("project_title") or None, "gone": not os.path.exists(path) if path else not source},
                "plain": not root["used"],
                **{k: mine[k] for k in ("id", "state", "why", "until", "reads", "can_redo", "via", "offer")}, "next": mine.get("next"),
                "is_offer": last["offer"] == "pending", "stages": [{k: s[k] for k in ("at", "label", "order")} for s in stages]}

    def things(self, *, type_: str = "", q: str = "", project: str = "", limit: int = 60) -> dict[str, Any]:
        where, args = ["traits<>''"], []
        kinds = [t for t in (type_ or "").split(",") if t]
        if kinds:
            # an object of a story is a card like the others in its app: what has traits and is neither somebody nor somewhere
            other = " OR (type NOT IN ('character','place') AND kind NOT IN ('character','place'))" if "item" in kinds else ""
            where.append(f"(type IN ({','.join('?' * len(kinds))}) OR kind IN ({','.join('?' * len(kinds))}){other})")
            args += [*kinds, *kinds]
        for word in fm._fold(q).split()[:8]:
            where.append("folded LIKE ?")
            args.append(f"%{word}%")
        if project:
            where.append("(project_uri=? OR project_title=?)")
            args += [project, project]
        rows = self.mat.rows(f"SELECT * FROM things WHERE {' AND '.join(where)} ORDER BY updated DESC, uri LIMIT ?", (*args, max(1, min(500, int(limit or 60)))))
        shown = self.mat._shown(rows)
        for raw, one in zip(rows, shown):
            stages = self.stages(raw)
            one["stages"] = [{k: s[k] for k in ("at", "label", "order")} for s in stages]
            one["values"] = fw.values_at(stages)
        return {"ok": True, "things": shown}

    # -- writing --------------------------------------------------------------------------------------------------------------
    def record(self, args: dict[str, Any], by: str = "") -> dict[str, Any]:
        """What an app made by itself from a thing of the world (its person chose the character in its own page)."""
        result = args.get("result") if isinstance(args.get("result"), dict) else {}
        plain, at = fw.split_moment(args.get("from"))
        row = self.mat.look(plain, fresh=True)
        if row is None:
            return {"ok": False, "status": 404, "reason": "not_found", "error": "from: no app has that thing"}
        ref = fm.parse_uri(result.get("uri")) if result.get("uri") else None
        if ref is None and not result.get("path"):
            return {"ok": False, "status": 400, "reason": "bad_request", "error": "result needs uri or path"}
        try:
            moment, values = self.snapshot(row, at)
        except ValueError as exc:
            return {"ok": False, "status": 400, "reason": "bad_moment", "error": str(exc)}
        there = self.mat.look(ref.uri, fresh=True) if ref else None
        type_ = str((there or {}).get("type") or result.get("type") or (self.mat.registry().type_of_kind(ref.app, ref.kind) if ref else fm.type_of_file(result["path"])) or "data")
        reads = fw.reads_for(type_, args.get("reads"))
        to = str(args.get("to") or (f"{ref.app}/{ref.kind}" if ref else type_))
        # what only a person can make (a sculpture they work on) says that it is behind, and does not offer to do it alone
        alone = bool(self.mat.routes(uri=row["uri"], to=to, limit=1).get("routes"))
        options = {**({"to": to} if alone else {}), **({"args": args["args"]} if isinstance(args.get("args"), dict) else {})}
        with self._lock:
            # The same result again: its record is brought up to date in its place.
            for m in self.mat.rows("SELECT id FROM made WHERE result_uri=? AND source_uri=? AND replaced_by IS NULL AND whole=1", (ref.uri, row["uri"])) if ref else []:
                self.mat.write("DELETE FROM made WHERE id=?", (m["id"],))
            new = self.mat.write(
                "INSERT INTO made(flow_id, result_uri, result_path, result_type, result_title, result_rev, app, into_uri, ts, source_uri, source_title, source_rev, route, options, "
                "whole, source_at, reads, used) VALUES('',?,?,?,?,?,?,'',?,?,?,?,'',?,1,?,?,?)",
                (ref.uri if ref else "", str(result.get("path") or ""), type_, str(result.get("title") or (there or {}).get("title") or ""), str((there or {}).get("revision") or ""),
                 ref.app if ref else str(args.get("app") or by or ""), time.time(), row["uri"], row["title"], row["revision"], json.dumps(options, ensure_ascii=False),
                 json.dumps(moment, ensure_ascii=False) if moment else "", json.dumps(reads), json.dumps(fw.only(values, reads), ensure_ascii=False)))
        refs = self.hub.facet("refs")
        if refs is not None and ref is not None:
            try:
                refs.link(row["uri"], ref.uri, "made_into", from_label=row["title"], to_label=str(result.get("title") or ""))
            except Exception:  # noqa: BLE001 - a hint, not the record
                logger.debug("no reference kept", exc_info=True)
        self._said(row["uri"], "made")
        return {"ok": True, "id": new, "at": moment, "reads": reads}

    def _found(self, args: dict[str, Any]) -> Optional[dict[str, Any]]:
        if args.get("id"):
            return next(iter(self.mat.made("m.id=?", (int(args["id"]),))), None)
        if args.get("uri"):
            rows = self.mat.made("m.result_uri=? AND m.whole=1 AND m.into_uri<>m.result_uri AND m.replaced_by IS NULL", (str(args["uri"]),))
            return next((m for m in rows if m["used"]), rows[0] if rows else None)
        return None

    _UNKNOWN = {"ok": False, "status": 404, "reason": "unknown", "error": "nothing here made that"}

    def redo(self, args: dict[str, Any], by: str = "hub") -> dict[str, Any]:
        """Make a result again from what its origin is now: an offer beside the old one. With ``at`` another than its own, it is
        made for that moment and both stay."""
        found = self._found(args)
        if found is None:
            return dict(self._UNKNOWN)
        if not found["used"]:
            return self.mat.redo({**args, "id": found["id"]}, by=by)
        own = json.loads(found["source_at"]) if found["source_at"] else None
        at = str(args.get("at") or "") or (own["id"] if own else "")
        other = bool(args.get("at")) and at != (own or {}).get("id")
        waiting = next(iter(self.mat.made("m.offers=? AND m.offer='pending'", (found["id"],))), None)
        if waiting and not other and not args.get("again"):
            return {"ok": True, "state": "waiting_decision", "offer": waiting["id"], "result": self.mat.made_row(waiting)["result"]}
        options = json.loads(found["options"] or "{}")
        answers = {**(options.get("args") or {}), **(args["args"] if isinstance(args.get("args"), dict) else {})}
        body = {**options, "uri": found["source_uri"] + (f"#at:{at}" if at else ""), **({"route": found["route"]} if found["route"] else {}),
                "reads": json.loads(found["reads"] or "[]"), **({"args": answers} if answers else {})}
        mark = {} if other else {"offers": found["id"]}
        answer = self.mat.runner.convert(body, by=by, **mark)
        if answer.get("reason") == "route_gone" and options.get("to"):
            answer = self.mat.runner.convert({k: v for k, v in body.items() if k != "route"}, by=by, **mark)
        return answer

    def redo_all(self, args: dict[str, Any], by: str = "hub") -> dict[str, Any]:
        """Everything of a character that has been left behind, one errand each."""
        row = self.mat.look(fw.split_moment(args.get("source"))[0], fresh=True)
        if row is None:
            return {"ok": False, "status": 404, "reason": "not_found", "error": "no app has that thing"}
        started = []
        for r in self._made(row["uri"], self.stages(row)):
            if r["state"] in ("old", "until") and r["can_redo"] and not r["offer"]:
                answer = self.redo({"id": r["id"], **({"at": r["until"]["at"]} if r["state"] == "until" else {})}, by=by)
                started.append({"id": r["id"], "title": r["result"]["title"], "ok": bool(answer.get("ok")), "conversion": answer.get("id"),
                                **({"error": answer["error"]} if answer.get("error") else {})})
        return {"ok": True, "started": started}

    def decide(self, args: dict[str, Any]) -> dict[str, Any]:
        """Keep the new one (the old one leaves the page, not its app) or the one there was."""
        found = self._found({"id": args.get("id")})
        if found is None or found["offer"] != "pending":
            return {"ok": False, "status": 404, "reason": "unknown", "error": "there is no offer with that id"}
        keep = args.get("keep") is True
        with self._lock:
            self.mat.write("UPDATE made SET offer=? WHERE id=?", ("kept" if keep else "discarded", found["id"]))
            if keep and found["offers"]:
                self.mat.write("UPDATE made SET replaced_by=? WHERE id=?", (found["id"], found["offers"]))
        old = next(iter(self.mat.made("m.id=?", (found["offers"],))), None) if found["offers"] else None
        self.hub.events.emit("world.decided", {"source": found["source_uri"], "result": found["result_uri"] or found["result_path"], "type": found["result_type"], "kept": keep,
                                               "before": (old or {}).get("result_uri") or (old or {}).get("result_path")})
        return {"ok": True, "id": found["id"], "kept": keep, "result": self.mat.made_row(found if keep or not old else old)["result"]}

    def undo(self, args: dict[str, Any]) -> dict[str, Any]:
        """Bring back an offer that was decided."""
        found = self._found({"id": args.get("id")})
        if found is None or found["offer"] not in ("kept", "discarded"):
            return {"ok": False, "status": 404, "reason": "unknown", "error": "there is nothing decided with that id"}
        with self._lock:
            self.mat.write("UPDATE made SET offer='pending' WHERE id=?", (found["id"],))
            if found["offers"]:
                self.mat.write("UPDATE made SET replaced_by=NULL WHERE id=? AND replaced_by=?", (found["offers"], found["id"]))
        self._said(found["source_uri"], "undone")
        return {"ok": True, "id": found["id"]}

    def accept(self, args: dict[str, Any]) -> dict[str, Any]:
        """It is right as it is: from now on it is measured against what the origin is today."""
        found = self._found(args)
        if found is None:
            return dict(self._UNKNOWN)
        row = self.mat.look(found["source_uri"], fresh=True) if found["source_uri"] else {"uri": "", "revision": file_revision(found["source_path"])}
        if row is None or not row["revision"]:
            return {"ok": False, "status": 404, "reason": "not_found", "error": "its origin is no longer there"}
        if not found["used"]:
            self.mat.write("UPDATE made SET source_rev=? WHERE id=?", (row["revision"], found["id"]))
            self._said(row["uri"] or found["source_path"], "accepted")
            return {"ok": True, "id": found["id"]}
        stages, reads = self.stages(row), json.loads(found["reads"] or "[]") or list(fw.PARTS)
        at = json.loads(found["source_at"]) if found["source_at"] else None
        if self._judged(found, stages)["state"] == "until":               # it also stands for what comes later
            at = None
        self.mat.write("UPDATE made SET used=?, source_at=?, source_rev=? WHERE id=?",
                       (json.dumps(fw.only(fw.values_at(stages, at), reads), ensure_ascii=False), json.dumps(at, ensure_ascii=False) if at else "", row["revision"], found["id"]))
        self._said(row["uri"], "accepted")
        return {"ok": True, "id": found["id"]}

    def moment(self, args: dict[str, Any]) -> dict[str, Any]:
        """Say which moment of the story a result stands for (``at`` empty: the latest)."""
        found = self._found(args)
        if found is None or not found["used"]:
            return dict(self._UNKNOWN)
        row = self.mat.look(found["source_uri"], fresh=True)
        try:
            moment, _ = self.snapshot(row, str(args.get("at") or "")) if row else (None, {})
        except ValueError as exc:
            return {"ok": False, "status": 400, "reason": "bad_moment", "error": str(exc)}
        self.mat.write("UPDATE made SET source_at=? WHERE id=?", (json.dumps(moment, ensure_ascii=False) if moment else "", found["id"]))
        self._said(found["source_uri"], "moment")
        return {"ok": True, "id": found["id"], "at": moment}

    def _said(self, source: str, what: str) -> None:
        self.hub.events.emit("world.changed", {"source": source, "what": what})

    # -- HTTP -------------------------------------------------------------------------------------------------------------------
    def get(self, req: Request) -> Optional[Any]:
        if req.path == "/api/world":
            return self.from_made(req.q("made")) if req.q("made") else self.made_of(req.q("of")) if req.q("of") else self.one(req.q("uri") or "")
        if req.path == "/api/world/things":
            return self.things(type_=req.q("type") or "", q=req.q("q") or "", project=req.q("project") or "", limit=req.q_int("limit", 60))
        return None

    def post(self, req: Request) -> Optional[Any]:
        if not req.path.startswith("/api/world/"):
            return None
        body = req.body if isinstance(req.body, dict) else {}
        by = str(req.caller() or "hub")
        does = {"made": lambda: self.record(body, by), "redo": lambda: self.redo_all(body, by) if body.get("source") else self.redo(body, by), "decide": lambda: self.decide(body),
                "undo": lambda: self.undo(body), "accept": lambda: self.accept(body), "moment": lambda: self.moment(body)}.get(req.path.rsplit("/", 1)[1])
        return None if does is None else deny_anonymous(req) or does()

    # -- tools --------------------------------------------------------------------------------------------------------------------
    @classmethod
    def tools(cls) -> list[dict[str, Any]]:
        uri = {"type": "string", "description": "hoard://<app>/<kind>/<id>, with #at:<moment> for a moment of the story."}

        def tool(name: str, description: str, props: dict[str, Any], required: tuple[str, ...] = (), read: bool = True) -> dict[str, Any]:
            return {"name": name, "description": description,
                    "inputSchema": {"type": "object", "properties": props, "additionalProperties": False, **({"required": list(required)} if required else {})},
                    **({"annotations": {"readOnlyHint": True}} if read else {})}
        return [
            tool("hub_world", "A character, place or object with everything the apps have made of it / un personaje en todas las apps.\nIts traits by moment of the story, each portrait, voice, "
                 "figure or sprite with the moment it stands for, whether it has been left behind and why (the scar comes later), pending offers and what could still be made. uri is the "
                 "origin; made is a result, to know who it is. Without either, the characters, places and objects there are (type, q, project). Keywords: retrato viejo, qué hay de este "
                 "personaje.",
                 {"uri": uri, "made": {"type": "string", "description": "Address of a result."}, "type": {"type": "string", "description": "character, place or codex."},
                  "q": {"type": "string"}, "project": {"type": "string"}, "limit": {"type": "integer", "minimum": 1, "maximum": 200}}),
            tool("hub_world_redo", "Make again what a change of a character left behind / rehacer un retrato, una voz o una figura.\nThe new one arrives as an offer beside the old one; "
                 "hub_world_decide keeps one. id (of hub_world) or uri of the result; at makes it for another moment and both stay; source redoes everything behind of that origin.",
                 {"id": {"type": "integer"}, "uri": uri, "at": {"type": "string"}, "source": uri, "args": {"type": "object"}, "wait_s": {"type": "number", "minimum": 0, "maximum": 100}},
                 read=False),
            tool("hub_world_decide", "Keep the new version or the one there was / quedarse con el nuevo o con el anterior.\nid is the offer's. action accept takes an outdated result (id) as "
                 "right as it is; undo brings an offer back.",
                 {"id": {"type": "integer"}, "keep": {"type": "boolean"}, "action": {"type": "string", "enum": ["decide", "accept", "undo"]}}, ("id",), read=False),
        ]

    def handlers(self) -> dict[str, Any]:
        def clean(answer: dict[str, Any]) -> dict[str, Any]:
            answer.pop("status", None)
            return answer

        def look(a: dict[str, Any]) -> dict[str, Any]:
            if a.get("made"):
                return clean(self.from_made(str(a["made"])))
            if a.get("uri"):
                return clean(self.one(str(a["uri"])))
            return self.things(type_=a.get("type") or "", q=a.get("q") or "", project=a.get("project") or "", limit=a.get("limit") or 40)

        def redo(a: dict[str, Any]) -> dict[str, Any]:
            if a.get("source"):
                return clean(self.redo_all(a, "hub-tool"))
            answer = self.redo(a, "hub-tool")
            return clean(self.mat.runner.wait(answer["id"], float(a.get("wait_s", 25))) if answer.get("ok") and isinstance(answer.get("id"), str) else answer)

        def decide(a: dict[str, Any]) -> dict[str, Any]:
            return clean({"accept": self.accept, "undo": self.undo}.get(a.get("action") or "", self.decide)(a))
        return {"hub_world": look, "hub_world_redo": redo, "hub_world_decide": decide}


__all__ = ["WorldFacet"]

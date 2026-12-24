"""Looking at a shortcut without running it: what would have come in last and what each step would leave, how often it would
have run in the past, and what can come after each step.

Nothing here changes anything or starts an app. What a step leaves is shown from what really came out of it before (a
trial, a run, a conversion made by hand along the same route), taken out of the app when it is only a matter of saving it
in another format, or said as unknown.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from typing import Any, Iterable, Optional

from .. import fam_materials as fm
from . import actions, jobs
from .materials_graph import Holder
from .rules import rule_matches
from .shortcuts_events import OWNERS, THINGS
from .shortcuts_model import EVENTS, QUIET_EVENTS, a_an, both, data_word, first_unmet, lower, month_times, once_at, tidy, _an
from .shortcuts_names import DATA_WORDS, VALUE_WORDS
from .shortcuts_run import view_of

logger = logging.getLogger("hoard_hub.shortcuts")
_COLUMNS = ("uri", "app", "kind", "type", "title", "summary", "updated", "created", "revision", "project_uri", "project_title", "formats")
PEEK = 1600
#: Ready-made requests for a text by the language model.
WRITE_PRESETS = (
    ("summary", ("Resumirlo", "Summarise it"), ("Resúmelo en cinco frases, con lo que cambia algo primero.", "Summarise it in five sentences, what matters first.")),
    ("keys", ("Sacar lo importante", "Pull out what matters"), ("Saca las ideas importantes en una lista corta, con las cifras y los nombres tal como están.", "List the important ideas briefly, keeping figures and names as they are.")),
    ("script", ("Hacer un guion para escucharlo", "Turn it into a script to listen to"), ("Conviértelo en un guion para escucharlo de seguido: frases cortas, sin listas ni enlaces, entre tres y cinco minutos.", "Turn it into a script to listen to in one go: short sentences, no lists or links, three to five minutes.")),
    ("translate", ("Traducirlo al inglés", "Translate it into Spanish"), ("Tradúcelo al inglés sin perder el tono.", "Translate it into Spanish keeping its tone.")),
)


def iso_of(ts: float) -> str:
    return fm.iso(ts) or ""


def ts_of(text: Any) -> float:
    try:
        return datetime.fromisoformat(str(text).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError):
        return 0.0


#: Conditions that need what a thing says, and how long the page waits for it.
_READS = ("thing.text", "result.text")
READ_AHEAD_S = 12.0
READ_CHARS = 20_000


class Looker:
    def __init__(self, facet: Any):
        self.facet, self.hub, self.store = facet, facet.hub, facet.store
        self._texts: dict[tuple[Any, Any], tuple[float, str]] = {}

    @property
    def materials(self) -> Any:
        return self.hub.facet("materials")

    def status(self) -> Any:
        """``materials.status`` asked once per app; what stands for «any thing» belongs to no app and stops nothing."""
        known: dict[str, dict[str, Any]] = {"": {"running": True, "can_start": True}}

        def of(app: str) -> dict[str, Any]:
            if app not in known:
                known[app] = self.materials.status(app)
            return known[app]
        return of

    # -- things -----------------------------------------------------------------------------------------------------------
    def rows(self, spec: dict[str, Any], *, since: float = 0.0, until: float = 0.0, by: str = "updated", limit: int = 50, uri: str = "") -> list[dict[str, Any]]:
        """The kept things a trigger or a ``with`` asks for, newest first."""
        if self.materials is None:
            return []
        known = list(self.materials.registry().names) or [""]
        date = "(CASE WHEN created<>'' THEN created ELSE updated END)" if by == "created" else "updated"
        where, args = [f"app IN ({','.join('?' * len(known))})"], list(known)
        if uri:
            where.append("uri=?")
            args.append(uri)
        if spec.get("type"):
            where.append("(type=? OR type LIKE ?)")
            args += [spec["type"], str(spec["type"]) + "/%"]
        for key in ("app", "kind"):
            if spec.get(key):
                where.append(f"{key}=?")
                args.append(spec[key])
        if spec.get("project"):
            where.append("(project_uri=? OR project_title=?)")
            args += [spec["project"], spec["project"]]
        for word in fm._fold(spec.get("q") or "").split()[:8]:
            where.append("folded LIKE ?")
            args.append(f"%{word}%")
        if since:
            where.append(f"{date}>=?")
            args.append(iso_of(since))
        if until:
            where.append(f"{date}<?")
            args.append(iso_of(until))
        found = self.materials.rows(f"SELECT {', '.join(_COLUMNS)} FROM things WHERE {' AND '.join(where)} ORDER BY {date} DESC, uri LIMIT ?", (*args, limit))
        return [self._row(r) for r in found]

    @staticmethod
    def _row(r: dict[str, Any]) -> dict[str, Any]:
        out = {k: r[k] for k in ("uri", "app", "kind", "type", "title", "summary", "updated", "created", "revision")}
        if r["project_uri"] or r["project_title"]:
            out["project"] = {"uri": r["project_uri"], "title": r["project_title"]}
        return out

    @staticmethod
    def fits(when: dict[str, Any], row: dict[str, Any]) -> bool:
        type_ = str(when.get("type") or "")
        return (not type_ or row["type"] == type_ or row["type"].startswith(type_ + "/")) and all(not when.get(k) or row.get(k) == when[k] for k in ("app", "kind"))

    def meets(self, doc: dict[str, Any], held: Optional[dict[str, Any]], event: Optional[dict[str, Any]] = None) -> Optional[dict[str, Any]]:
        """The condition of ``only`` that is not met, or None."""
        ctx = actions.base_context(event=event or {}, thing=view_of(held) or {}, result=view_of(held) or {})
        conds = [c for c in doc.get("only") or [] if isinstance(c, dict)]
        reads = [c for c in conds if held and str(c.get("field")) in _READS]
        unmet = first_unmet([c for c in conds if c not in reads], ctx)      # what is at hand first: reading a thing asks its app
        if unmet is not None or not reads:
            return unmet
        ctx["thing"]["text"] = ctx["result"]["text"] = self.peek_text(held, READ_CHARS)
        return first_unmet(reads, ctx)

    def _read_ahead(self, doc: dict[str, Any], rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """The texts a condition will look at, asked several at once. What an app has not given in time is judged by its summary."""
        plain = {**doc, "only": [c for c in doc.get("only") or [] if isinstance(c, dict) and str(c.get("field")) not in _READS]}
        if len(rows) > 2 and len(plain["only"]) < len(doc.get("only") or []):
            wanted = [r for r in rows if self._known_text(r) is None and self.meets(plain, r) is None]
            pool = ThreadPoolExecutor(6, "hub-shortcut-read")
            for row in wanted:
                pool.submit(self.peek_text, row)
            until = time.monotonic() + READ_AHEAD_S
            while time.monotonic() < until and any(self._known_text(r) is None for r in wanted):
                time.sleep(0.02)
            pool.shutdown(wait=False, cancel_futures=True)
            for row in wanted:
                if self._known_text(row) is None:
                    self._keep_text(row, str(row.get("summary") or ""), late=True)
        return rows

    def _known_text(self, row: dict[str, Any]) -> Optional[str]:
        kept = self._texts.get((row.get("uri"), row.get("revision") or row.get("updated")))
        return kept[1] if kept and time.monotonic() < kept[0] else None

    def _keep_text(self, row: dict[str, Any], text: str, late: bool = False) -> str:
        if len(self._texts) > 1000:
            self._texts.clear()
        self._texts[(row.get("uri"), row.get("revision") or row.get("updated"))] = (time.monotonic() + (30 if late or not text else 1800), text)
        return text

    # -- what an event brings ------------------------------------------------------------------------------------------------
    def from_event(self, event: dict[str, Any], spec: Optional[dict[str, Any]] = None) -> Optional[dict[str, Any]]:
        """What an event has in hand: the thing, the file or the address it names."""
        data = event.get("data") if isinstance(event.get("data"), dict) else {}
        if spec and spec.get("from") == "event" and spec.get("field"):
            values = [actions._lookup({"event": event}, str(spec["field"]))]
        else:
            values = [data.get(k) for k in ("uri", "ref", "result", "thing", "path", "file", "url", "href")]
        title = str(data.get("title") or data.get("name") or "")
        for value in values:
            if isinstance(value, dict):
                value = value.get("uri")
            if not isinstance(value, str) or not value:
                continue
            ref = fm.parse_uri(value)
            if ref is not None:
                row = self.facet.row(ref.uri)
                reg = self.materials.registry() if self.materials else None
                return row or {"uri": ref.uri, "app": ref.app, "kind": ref.kind, "type": reg.type_of_kind(ref.app, ref.kind) if reg else "data", "title": title or ref.id}
            if value.startswith(("http://", "https://")):
                return {"type": "link/url", "url": value, "title": title or value}
            if os.path.isabs(value) and os.path.isfile(value):
                return {"type": fm.type_of_file(value), "path": value, "title": title or os.path.splitext(os.path.basename(value))[0]}
            if spec and spec.get("field"):
                return {"type": "text/plain", "text": value, "title": title or value[:80]}
        told = THINGS.get(str(event.get("type") or "")) if not (spec and spec.get("field")) else None
        if told and data.get(told[2]) not in (None, "") and self.materials and (told[0], told[1]) in self.materials.registry().kinds:       # it only says which one
            uri = f"hoard://{told[0]}/{told[1]}/{data[told[2]]}"
            return self.facet.row(uri) or {"uri": uri, "app": told[0], "kind": told[1], "type": self.materials.registry().type_of_kind(told[0], told[1]), "title": title or str(data.get("merchant") or data[told[2]])}
        return None

    def _event_input(self, doc: dict[str, Any], event: dict[str, Any]) -> dict[str, Any]:
        data = event.get("data") if isinstance(event.get("data"), dict) else {}
        title = str(data.get("title") or data.get("subject") or data.get("name") or data.get("merchant") or data.get("app") or "")
        return {"trigger": {"kind": "event", "type": event.get("type"), "event_id": event.get("id"), "ts": event.get("ts"), "title": title, "app": event.get("source")}, "event": event,
                "held": self.from_event(event, doc.get("with"))}

    def matches_event(self, doc: dict[str, Any], event: dict[str, Any]) -> bool:
        return rule_matches({"when": {k: v for k, v in doc["when"].items() if k in ("type", "source", "where")}}, event)

    # -- what comes in --------------------------------------------------------------------------------------------------------
    def gather(self, doc: dict[str, Any], since: float = 0.0, until: float = 0.0) -> list[dict[str, Any]]:
        """The inputs a clock, an event or a button would work on now: ``[{held?, many?, things?}]``. Empty when it has to
        work on things and there are none."""
        spec = doc.get("with")
        if not spec or spec["from"] in ("event", "selected"):
            return [{"held": None}]
        if spec["from"] == "text":
            text = str(spec.get("text") or "")
            return [{"held": {"type": "text/markdown", "text": text, "title": text.strip().split("\n")[0][:80]}}]
        if spec["from"] == "one":
            row = self.facet.row(spec.get("uri"))
            return [{"held": row}] if row else []
        most = 300 if spec.get("as") == "together" else 60                # those of a whole month fit; what is left out would be left out without a word
        limit = max(1, min(most, int(spec.get("limit") or most)))
        rows = [r for r in self._read_ahead(doc, self.rows(spec, since=since, until=until, limit=limit * 3)) if self.meets(doc, r) is None][:limit]
        if not rows:
            return []
        if spec.get("as") == "together":
            rows = rows[::-1]                                            # in the order they came
            titles = ", ".join(r["title"] for r in rows)
            return [{"held": None, "many": [r["uri"] for r in rows], "things": rows,
                     "joined": {"type": "text/markdown", "title": both(doc["name"])["es"] or titles[:80], "summary": titles[:300], "count": len(rows), "made_of": [f"{r['uri']}@{r.get('revision') or ''}" for r in rows]}}]
        return [{"held": r} for r in rows]

    def since_of(self, doc: dict[str, Any], now: float, last: float = 0.0) -> float:
        spec = doc.get("with") or {}
        word = str(spec.get("since") or "")
        days = {"1d": 1, "7d": 7, "30d": 30}.get(word)
        if days:
            return now - days * 86400
        return last or now - 7 * 86400 if word == "last" else 0.0

    def inputs(self, doc: dict[str, Any], limit: int = 6) -> list[dict[str, Any]]:
        """The latest things or events that would have started it, newest first."""
        when, on = doc["when"], doc["when"].get("on")
        now = time.time()
        if on == "thing":
            rows = self.rows(when, by="updated" if when.get("change") in ("changed", "any") else "created", limit=limit * 12)
            rows = [r for r in self._read_ahead(doc, rows) if self.meets(doc, r) is None][:limit]
            return [{"trigger": self._thing_trigger(r, when), "held": r} for r in rows]
        if on == "event":
            found = []
            for event in self.hub.events.query(type=str(when.get("type") or "*"), limit=400):
                if self.matches_event(doc, event):
                    one = self._event_input(doc, event)
                    if self.meets(doc, one["held"], event) is None:
                        found.append(one)
                if len(found) >= limit:
                    break
            return [y for one in found for y in self._with(doc, one, now)][:limit]
        trigger = {"kind": on or "", "ts": now}
        spec = doc.get("with") or {}
        if spec.get("from") == "selected":
            rows = [r for r in self._read_ahead(doc, self.rows(spec, limit=limit * 4)) if self.meets(doc, r) is None][:limit]
            return [{"trigger": {**trigger, "uri": r["uri"], "title": r["title"], "app": r["app"]}, "held": r} for r in rows]
        return [{"trigger": {**trigger, "title": (g.get("held") or g.get("joined") or {}).get("title") or ""}, **g} for g in self.gather(doc, self.since_of(doc, now, self.facet.last_run(doc.get("id"))))][:limit]

    @staticmethod
    def _thing_trigger(row: dict[str, Any], when: dict[str, Any]) -> dict[str, Any]:
        stamp = ts_of(row["updated"] if when.get("change") in ("changed", "any") else row["created"] or row["updated"])
        return {"kind": "thing", "uri": row["uri"], "title": row["title"], "app": row["app"], "ts": stamp}

    def _with(self, doc: dict[str, Any], one: dict[str, Any], now: float) -> list[dict[str, Any]]:
        spec = doc.get("with")
        if not spec or spec["from"] == "event":
            return [one]
        return [{**one, **g} for g in self.gather(doc, self.since_of(doc, now, self.facet.last_run(doc.get("id"))))]

    # -- the text of a thing without waking anyone ---------------------------------------------------------------------------------
    def peek_text(self, held: Optional[dict[str, Any]], limit: int = 6000) -> str:
        if not held:
            return ""
        if not held.get("uri"):
            return self.facet.runner.text_of(held, limit)
        known = self._known_text(held)
        if known is not None:
            return known[:limit]
        ref = fm.parse_uri(held["uri"])
        if ref and self.materials and self.materials.status(ref.app)["running"]:
            return self._keep_text(held, self.facet.runner.text_of(held, READ_CHARS))[:limit]
        kept = self.materials.rows("SELECT body FROM previews WHERE uri=?", (held["uri"],)) if self.materials else []
        blocks = json.loads(kept[0]["body"]).get("blocks") or [] if kept else []
        return "\n\n".join(str(b.get("text") or "") for b in blocks if b.get("as") in ("text", "code"))[:limit] or str(held.get("summary") or "")

    # -- what each step would leave ---------------------------------------------------------------------------------------------------
    @staticmethod
    def key(step: dict[str, Any], held: Optional[dict[str, Any]]) -> str:
        """The same step over the same thing at the same revision leaves the same."""
        held = held or {}
        what = [held.get("made_of") or held.get("uri") or held.get("path") or held.get("url") or "", held.get("revision") or "", "" if held.get("made_of") else hashlib.sha1(str(held.get("text") or "").encode()).hexdigest() if not held.get("uri") else ""]
        how = {k: step.get(k) for k in ("do", "to", "chain", "export", "into", "text", "args", "title", "app", "tool", "procedure", "inputs") if step.get(k)}
        return hashlib.sha1(json.dumps([how, what], sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()

    def remember(self, step: dict[str, Any], before: Optional[dict[str, Any]], after: Optional[dict[str, Any]]) -> None:
        if after and step.get("do") in ("make", "write", "procedure", "tool") and before != after:
            self.store.write("INSERT OR REPLACE INTO tried(key, held, ts) VALUES(?,?,?)", (self.key(step, before), json.dumps(after, ensure_ascii=False, default=str), time.time()))

    def _tried(self, step: dict[str, Any], held: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
        found = self.store.rows("SELECT held, ts FROM tried WHERE key=?", (self.key(step, held),))
        if not found:
            return None
        out = json.loads(found[0][0])
        if out.get("uri"):
            row = self.facet.row(out["uri"])
            if row is None and self.materials and fm.parse_uri(out["uri"]) and fm.parse_uri(out["uri"]).app in self.materials.registry().declared:
                return None                                              # it was deleted since
            out = {**out, **(row or {})}
        elif out.get("path") and not os.path.isfile(out["path"]):
            return None
        return {**out, "at": iso_of(found[0][1])}

    @staticmethod
    def chain_of(route: str) -> tuple[list[str], str]:
        """The steps a stored route goes through and the format it ends in."""
        parts = str(route or "").split(">")[1:]
        return parts[1::2], parts[-1] if len(parts) % 2 else ""

    def _made(self, step: dict[str, Any], held: Optional[dict[str, Any]], same: bool = True) -> Optional[dict[str, Any]]:
        """A result that already came out along the same steps: of the same thing, or of any (``same=False``)."""
        if self.materials is None or step.get("into") or not (step.get("chain") or step.get("export")):
            return None
        if same and not (held or {}).get("uri"):
            return None
        last = str((step.get("chain") or [""])[-1])
        where, args = ("m.whole=1 AND m.source_uri=?", (held["uri"],)) if same else ("m.whole=1 AND m.route LIKE ?", (f"%{last}%",))
        for m in self.materials.made(where, args)[:80]:
            chain, export = self.chain_of(m["route"])
            if chain != list(step.get("chain") or []) or export != str(step.get("export") or "") or self.materials._late(m) and same:
                continue
            row = self.materials.made_row(m)["result"]
            if row["gone"] or row["path"] and not os.path.isfile(row["path"]):
                continue
            kept = self.facet.row(row["uri"]) if row["uri"] else None
            return {**{k: v for k, v in row.items() if k in ("uri", "path", "type", "title", "app") and v}, **(kept or {}), "at": fm.iso(m["ts"])}
        return None

    def preview(self, doc: Any, chosen: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        """What came in last and what each step would have left: ``{inputs, input, steps: [{id, in, out, how, ...}]}``."""
        doc = tidy(doc)
        found = self.inputs(doc)
        one = self._chosen(doc, chosen, found) or (found[0] if found else None)
        held = (one or {}).get("held") or (one or {}).get("joined")
        out: dict[str, Any] = {"ok": True, "inputs": [self._brief(i) for i in found], "input": self._brief(one) if one else None, "steps": []}
        if one and one.get("things"):
            out["input"]["things"] = [view_of(r) for r in one["things"]]
        holder = self._start(doc, held)
        run = {"shortcut": doc.get("id") or "", "name": both(doc["name"]), "event": (one or {}).get("event"), "first": held, "held": held, "steps": [], "by": "person"}
        going = True
        for step in doc["steps"]:
            row: dict[str, Any] = {"id": step["id"], "in": view_of(held), "out": None, "how": "none"}
            if not going:
                row["how"] = "stopped"
                out["steps"].append(row)
                continue
            run["held"] = held
            ctx = self.facet.runner.context(run)
            do = step.get("do")
            before = held
            if do == "make":
                holder, after = self._look_at_make(step, holder, held, row)
                held = after
            elif do == "write":
                got = self._tried(step, held) if held else None
                row.update(out=view_of(got), how="before" if got else "try")
                if held and not got:
                    row["handed"] = self.peek_text(held)[:PEEK]
                holder = self._loose("text/markdown")
                held = got or {"type": "text/markdown", "title": str(actions.render(step.get("title") or "", ctx)) or (held or {}).get("title") or "", "ghost": True}
            elif do == "if":
                conds = step.get("all") or []
                if any(str(c.get("field")) in ("result.text", "thing.text") for c in conds if isinstance(c, dict)):
                    ctx["result"]["text"] = self.peek_text(held)
                    ctx["thing"]["text"] = self.peek_text((one or {}).get("held"))
                unmet = first_unmet(conds, ctx) if held or run["event"] else None
                going = unmet is None
                row.update(how="live", passes=going)
            elif do == "notify":
                row.update(how="live", says={"title": str(actions.render(step.get("title") or "", ctx)) or (held or {}).get("title") or both(doc["name"])["es"], "body": str(actions.render(step.get("body") or "", ctx))})
            elif do == "save":
                row.update(how="live", says={"title": os.path.join(str(actions.render(step.get("folder") or "", ctx)), str((held or {}).get("name") or (held or {}).get("title") or "")), "body": ""})
            elif do == "order":
                row.update(how="live", pieces=self._pieces(str(actions.render(step.get("text") or "", ctx)), held))
            elif do in ("faustus", "procedure"):
                row.update(how="live" if do == "faustus" else "try", says={"title": str(actions.render(step.get("text") or step.get("title") or "", ctx)), "body": ""})
                if do == "procedure":
                    holder = self._loose("text/markdown")
                    held = {"type": "text/markdown", "title": str(step.get("title") or ""), "ghost": True}
            elif do in actions.KINDS:
                args = actions.render(step.get("args") or step.get("data") or {}, ctx)
                row.update(how="live", args=[{"name": k, "value": _flat(v)} for k, v in (args.items() if isinstance(args, dict) else ())][:14])
                got = self._tried(step, held)
                if got:
                    row.update(out=view_of(got), how="before")
                    held = got
            else:
                row["how"] = "live"
            if held is not None and held.get("ghost"):
                row["expects"] = {k: v for k, v in view_of(held).items() if k in ("type", "title", "app", "kind")}
            row["same"] = held is before
            out["steps"].append(row)
        return out

    def _pieces(self, text: str, held: Optional[dict[str, Any]]) -> list[dict[str, Any]]:
        """What an order would make, without starting it."""
        orders = self.hub.facet("orders")
        if orders is None or not text.strip():
            return []
        try:
            plan = orders.plan({"words": text, "things": self.facet.runner.as_things(held) if held and not held.get("ghost") else []})
        except Exception:  # noqa: BLE001 - the page goes on without it
            logger.debug("the order was not planned", exc_info=True)
            return []
        return [{"name": p.get("name"), "type": p.get("type"), "title": p.get("title")} for p in plan.get("pieces") or [] if not p.get("implicit")] \
            + [{"name": both(m.get("name") or m.get("words") or ""), "missing": True, "why": both(m.get("why"))} for m in plan.get("missing") or [] if isinstance(m, dict)]

    def _look_at_make(self, step: dict[str, Any], holder: Optional[Holder], held: Optional[dict[str, Any]], row: dict[str, Any]) -> tuple[Optional[Holder], Optional[dict[str, Any]]]:
        end = self.after(holder, step) if holder else None
        shown = end or (self._loose(str(step.get("export") or "")) if step.get("export") else None)
        ghost = {"type": shown.type if shown else "data", "title": (held or {}).get("title") or "", "ghost": True, **({"app": shown.app, "kind": shown.kind} if shown and shown.app else {})}
        if held is None:
            return shown, None if not shown else ghost
        real = not held.get("ghost")
        got = (self._tried(step, held) or self._made(step, held)) if real else None
        if got:
            row.update(out=view_of(got), how="before")
            return shown, got
        if real and step.get("export") and not step.get("chain") and held.get("uri"):
            ref = fm.parse_uri(held["uri"])
            if ref and self.materials.status(ref.app)["running"]:
                taken = self.materials.take(held["uri"], str(step["export"]))
                if taken.get("ok"):
                    out = {k: taken[k] for k in ("type", "title", "path", "text", "url", "name") if taken.get(k)}
                    row.update(out=view_of(out), how="live")
                    return shown, out
        row["how"] = "try"
        if real and shown is not None:
            takes = [t for e in self._entries(step) for t in e["types"]]
            if any(t.startswith(("text", "quote", "page")) for t in takes):
                row["handed"] = self.peek_text(held)[:PEEK]
        like = self._made(step, None, same=False)
        if like:
            row["like"] = view_of(like)
        if isinstance(step.get("into"), str) and step["into"]:
            target = self.facet.row(step["into"])
            row["into"] = view_of(target)
        elif isinstance(step.get("into"), dict):
            app, _, kind = str(step["into"].get("latest") or "").partition("/")
            rows = self.rows({"app": app, "kind": kind, "q": step["into"].get("q") or ""}, limit=1)
            row["into"] = view_of(rows[0]) if rows else None
        return shown, ghost

    def _entries(self, step: dict[str, Any]) -> list[dict[str, Any]]:
        reg = self.materials.registry()
        out = []
        for name in (step.get("chain") or [])[:1]:
            app, _, entry_id = str(name).partition(":")
            out += [e for a, e in reg.accepts if a == app and e["id"] == entry_id.split("#")[0]]
        return out

    def _chosen(self, doc: dict[str, Any], chosen: Any, found: list[dict[str, Any]]) -> Optional[dict[str, Any]]:
        if not isinstance(chosen, dict):
            return None
        if chosen.get("event_id"):
            event = self.hub.events.get(int(chosen["event_id"]))
            return self._event_input(doc, event) if event else None
        if chosen.get("uri"):
            hit = next((i for i in found if (i.get("held") or {}).get("uri") == chosen["uri"]), None)
            row = self.facet.row(chosen["uri"])
            return hit or ({"trigger": self._thing_trigger(row, doc["when"]) if row else {}, "held": row} if row else None)
        for key in ("text", "path", "url"):
            if chosen.get(key):
                value = str(chosen[key])
                type_ = {"text": "text/markdown", "url": "link/url"}.get(key) or fm.type_of_file(value)
                return {"trigger": {"kind": "button", "ts": time.time(), "title": chosen.get("title") or value[:80]}, "held": {"type": chosen.get("type") or type_, key: value, "title": chosen.get("title") or os.path.basename(value)[:80]}}
        return None

    @staticmethod
    def _brief(one: dict[str, Any]) -> dict[str, Any]:
        trigger = dict(one["trigger"])
        if trigger.get("ts"):
            trigger["when"] = iso_of(trigger["ts"])
        return {"trigger": trigger, "held": view_of(one.get("held") or one.get("joined")), **({"many": one["many"]} if one.get("many") else {})}

    # -- types: what is in hand after each step ------------------------------------------------------------------------------------------------
    def _loose(self, type_: str) -> Optional[Holder]:
        return self.materials.registry().loose(type_) if self.materials and fm.is_type(type_) else None

    def any_of(self, spec: dict[str, Any]) -> Optional[Holder]:
        """What stands for «a thing of this kind» before there is one."""
        if self.materials is None:
            return None
        reg = self.materials.registry()
        app, kind, type_ = str(spec.get("app") or ""), str(spec.get("kind") or ""), str(spec.get("type") or "")
        if app and kind:
            return reg.holder(app, kind)
        kinds = [(key, k) for key, k in reg.kinds.items() if (not app or key[0] == app) and (not kind or key[1] == kind) and (not type_ or fm.split_type(k["type"])[0] == fm.split_type(type_)[0])]
        if not kinds:
            return self._loose(type_) if type_ else None
        if len(kinds) == 1:
            return reg.holder(*kinds[0][0])
        formats = tuple(dict.fromkeys(f for _key, k in kinds for f in k.get("formats") or ()))
        return Holder(type=type_ or kinds[0][1]["type"], formats=formats, app="", kind="*")

    def _start(self, doc: dict[str, Any], held: Optional[dict[str, Any]] = None) -> Optional[Holder]:
        if held and not held.get("ghost"):
            found = self.facet.runner.holder(held)
            if found is not None:
                return found
        when, spec = doc["when"], doc.get("with") or {}
        if when.get("on") == "thing":
            return self.any_of(when)
        if spec.get("from") in ("things", "selected"):
            return self._loose("text/markdown") if spec.get("as") == "together" else self.any_of(spec)
        if spec.get("from") == "text":
            return self._loose("text/markdown")
        if spec.get("from") == "one":
            ref = fm.parse_uri(spec.get("uri"))
            return self.materials.registry().holder(ref.app, ref.kind) if ref and self.materials else None
        if spec.get("from") == "event" and spec.get("type"):
            return self._loose(str(spec["type"]))
        told = THINGS.get(str(when.get("type") or "")) if when.get("on") == "event" and spec.get("from") in (None, "event") and not spec.get("field") else None
        return self.materials.registry().holder(told[0], told[1]) if told and self.materials and (told[0], told[1]) in self.materials.registry().kinds else None

    def after(self, holder: Optional[Holder], step: dict[str, Any]) -> Optional[Holder]:
        """What is in hand after a step, from what was."""
        do = step.get("do")
        if do in ("write", "procedure"):
            return self._loose("text/markdown")
        if do == "tool" and self.materials is not None:
            reg = self.materials.registry()
            entry = next((e for a, e in reg.accepts if a == step.get("app") and e["tool"] == step.get("tool") and e["gives"]), None)
            return reg._out(str(step["app"]), entry, entry["gives"][0]) if entry else holder
        if do != "make" or holder is None:
            return holder
        into = step.get("into")
        spot = None
        if isinstance(into, dict):
            spot = tuple(str(into.get("latest") or "").split("/", 1))
        elif into:
            ref = fm.parse_uri(into)
            spot = (ref.app, ref.kind) if ref else None
        route = self.facet.runner.follow(holder, step, spot if spot and len(spot) == 2 else None)
        if route is None:
            return None
        return self._loose(route.export) if route.export else route.end

    def check_make(self, doc: dict[str, Any]) -> dict[str, dict[str, str]]:
        """The ``make`` steps no installed app can do from what they would be handed: ``{step id: {es, en}}``."""
        out: dict[str, dict[str, str]] = {}
        holder = self._start(doc)
        for step in doc["steps"]:
            if step.get("do") == "make":
                if holder is None:
                    if doc["when"].get("on") != "event":
                        out[step["id"]] = {"es": "Di antes con qué cosa se hace", "en": "Say first what thing it works on"}
                    return out
                after = self.after(holder, step)
                if after is None:
                    out[step["id"]] = {"es": "Ninguna app instalada puede hacer esto", "en": "No installed app can do this"}
                    return out
                missing = [a for a in self._asks(step) if a["required"] and a.get("default") is None and (step.get("args") or {}).get(a["arg"]) in (None, "")]
                if missing:
                    out[step["id"]] = {"es": "Falta: " + ", ".join(a["label"]["es"].lower() for a in missing), "en": "Missing: " + ", ".join(a["label"]["en"].lower() for a in missing)}
                holder = after
            else:
                holder = self.after(holder, step)
        return out

    def _asks(self, step: dict[str, Any]) -> list[dict[str, Any]]:
        reg, out = self.materials.registry(), []
        for name in step.get("chain") or []:
            app, _, entry_id = str(name).partition(":")
            pool = [e for a, e in reg.accepts if a == app] + list(reg.delivers.get(app, ()))
            entry = next((e for e in pool if e["id"] == entry_id.split("#")[0]), None)
            out += [{**a, "app": app} for a in (entry or {}).get("asks") or []]
        return out

    # -- what can come next -----------------------------------------------------------------------------------------------------------------------
    def options(self, doc: Any, after: str = "") -> dict[str, Any]:
        """Everything that can be done after a step (or first): ``{holds, groups: [{id, name, options: [{title, detail, app, step}]}]}``."""
        doc = tidy(doc)
        holder, held_type = self._start(doc), None
        for step in doc["steps"]:
            if after == "":
                break
            holder = self.after(holder, step)
            if step["id"] == after:
                break
        groups: list[dict[str, Any]] = []
        if holder is not None and self.materials is not None:
            reg = self.materials.registry()
            held_type = {"type": holder.type, "label": self.label(holder), "app": holder.app}
            shown, seen = [], set()
            status = self.status()
            for route in reg.routes(holder, "", status=status, trust=self.materials.trust(), limit=60, outside=True):
                chain = [s.id for s in route.steps]
                key = (tuple(chain), route.export)
                if route.blocked or key in seen:
                    continue
                seen.add(key)
                told = reg.describe(route, status)
                outside = any(s.entry["outside"] for s in route.steps)
                step = {"do": "make", "to": route.export or (route.end.key if route.end.thing else route.end.type), "chain": chain, **({"outside": True} if outside else {})}
                title = fm.label_of("text") if told["to_type"] in ("text/markdown", "text/plain") else told["to_label"]
                shown.append({"title": title, "detail": told["does"], "app": told["app"], "via": [s.app for s in route.steps], "time": told["time"], "needs": told["needs"],
                              "type": told["to"], "asks": told["asks"], "outside": outside, "step": step})
            if shown:
                groups.append({"id": "make", "name": {"es": "Convertirlo en", "en": "Turn it into"}, "options": shown})
            adds = []
            for app, entry in reg.accepts:
                if entry["into"] is None or app == holder.app and holder.thing or entry["outside"]:
                    continue
                if reg.enters(holder, app, entry) is None:
                    continue
                label = (reg.kinds.get((app, entry["into"])) or {}).get("label") or {"es": entry["into"], "en": entry["into"]}
                adds.append({"title": label, "detail": entry["does"], "app": app, "via": [app], "time": entry["time"], "needs": entry["needs"], "type": reg.type_of_kind(app, entry["into"]), "asks": entry["asks"],
                             "into": f"{app}/{entry['into']}", "step": {"do": "make", "to": "", "chain": [f"{app}:{entry['id']}"], "into": {"latest": f"{app}/{entry['into']}"}}})
            if adds:
                groups.append({"id": "add", "name": {"es": "Añadirlo a", "en": "Add it to"}, "options": adds})
            if holder.thing:
                saves = [{"title": fm.label_of(f), "detail": {"es": f"Lo guarda como {fm.label_of(f)['es']}", "en": f"Saves it as {fm.label_of(f)['en']}"}, "app": holder.app, "via": [holder.app], "time": "seconds",
                          "needs": [], "type": fm.split_type(f)[0], "asks": [], "step": {"do": "make", "to": f, "chain": [], "export": f}} for f in dict.fromkeys(holder.formats) if "/" in f]
                if saves:
                    groups.append({"id": "save", "name": {"es": "Sacarlo como", "en": "Take it out as"}, "options": saves})
            if self._readable(holder):
                groups.append({"id": "write", "name": {"es": "Escribir a partir de eso", "en": "Write from it"}, "options": [
                    {"title": {"es": t[0], "en": t[1]}, "detail": {"es": "Lo escribe el modelo de las Sparks", "en": "Written by the local model"}, "app": "", "via": [], "time": "minutes", "needs": ["model"], "type": "text", "asks": [],
                     "step": {"do": "write", "text": ask[0 if self.facet.lang() == "es" else 1]}} for _id, t, ask in WRITE_PRESETS]
                    + [{"title": {"es": "Otra cosa", "en": "Something else"}, "detail": {"es": "Tú dices qué", "en": "You say what"}, "app": "", "via": [], "time": "minutes", "needs": ["model"], "type": "text", "asks": [], "step": {"do": "write", "text": ""}}]})
        groups.append({"id": "then", "name": {"es": "Y además", "en": "And also"}, "options": self._plain_options(holder)})
        return {"ok": True, "holds": held_type, "groups": groups}

    @staticmethod
    def _readable(holder: Holder) -> bool:
        return fm.is_textual(holder.type) or any(fm.is_textual(f) for f in holder.formats)

    def _plain_options(self, holder: Optional[Holder]) -> list[dict[str, Any]]:
        def one(es: str, en: str, step: dict[str, Any], icon: str, detail: tuple[str, str] = ("", ""), app: str = "") -> dict[str, Any]:
            return {"title": {"es": es, "en": en}, "detail": {"es": detail[0], "en": detail[1]}, "icon": icon, "app": app, "via": [], "asks": [], "needs": [], "step": step}
        rows = [one("Avisarte", "Tell you", {"do": "notify", "title": "${result.title}"}, "note")]
        if holder is not None:
            rows += [one("Dejarlo en la bandeja", "Leave it in the tray", {"do": "tray"}, "tray")]
            if holder.thing:
                rows.append(one("Abrirlo", "Open it", {"do": "open"}, "open"))
                if self.hub.facet("desk") is not None:
                    rows.append(one("Ponerlo en un proyecto", "Put it in a project", {"do": "place", "project": ""}, "data"))
            rows.append(one("Guardar una copia en una carpeta", "Save a copy in a folder", {"do": "save", "folder": ""}, "save"))
        rows.append(one("Seguir solo si…", "Go on only if…", {"do": "if", "all": [{"field": "result.title" if holder is not None else "event.data.title", "op": "contains", "value": ""}]}, "search"))
        if holder is not None and self.hub.facet("orders") is not None:
            rows.append(one("Encargar varias piezas", "Order several pieces", {"do": "order", "text": ""}, "orders", ("Un retrato, su modelo 3D y una figura; cada una espera a que la conserves", "A portrait, its 3D model and a figure; each waits for you to keep it")))
        rows.append(one("Encargárselo a Faustus", "Leave it to Faustus", {"do": "faustus", "text": "", "at": "now"}, "faustus", ("Trabaja aparte y te lo enseña para conservar o descartar", "It works apart and shows it to you to keep or discard"), "faustus"))
        rows.append(one("Dejárselo a Faustus para esta noche", "Leave it to Faustus for tonight", {"do": "faustus", "text": "", "at": "tonight"}, "moon", app="faustus"))
        rows.append(one("Ejecutar un procedimiento de Faustus", "Run a procedure of Faustus", {"do": "procedure", "procedure": "", "inputs": {}}, "play", app="faustus"))
        for mode in self.facet.modes():
            title = both(mode["name"])
            rows.append(one(f"Entrar en el modo {title['es']}" if mode["id"] != "todo" else "Salir del modo", f"Enter the {title['en']} mode" if mode["id"] != "todo" else "Leave the mode",
                            {"do": "hub", "tool": "hub_mode_set", "args": {"mode": mode["id"]}}, "app"))
        rows += [one("Apuntarlo para el resumen del día", "Note it for the digest of the day", {"do": "event", "type": "digest.item", "data": {"title": "${result.title}", "url": "${result.open}"}}, "note"),
                 one("Hacer una copia de seguridad", "Make a backup", {"do": "hub", "tool": "hub_backup_run", "args": {}}, "save"),
                 one("Abrir o cerrar una app", "Open or close an app", {"do": "start_app", "app": ""}, "app"),
                 one("Usar una herramienta de una app", "Use a tool of an app", {"do": "tool", "app": "", "tool": "", "args": {}}, "app", ("Con todos sus datos", "With all its fields")),
                 one("Usar una herramienta del Hub", "Use a tool of the Hub", {"do": "hub", "tool": "", "args": {}}, "app"),
                 one("Avisar a las demás apps", "Tell the other apps", {"do": "event", "type": "", "data": {}}, "go", ("Publica un evento", "Publishes an event"))]
        return rows

    def label(self, holder: Holder) -> dict[str, str]:
        return self.materials.registry().end_label(holder) if holder.kind != "*" else fm.label_of(fm.split_type(holder.type)[0])

    # -- the past -----------------------------------------------------------------------------------------------------------------------------------
    def past(self, doc: Any, days: float = 7, now: Optional[float] = None, limit: int = 40) -> dict[str, Any]:
        """The runs it would have had in the last days, with what it would have worked on."""
        doc = tidy(doc)
        now = now or time.time()
        since = now - max(0.25, min(366.0, float(days))) * 86400
        on, when = doc["when"].get("on"), doc["when"]
        found: list[dict[str, Any]] = []
        left = {"only": 0, "cooldown": 0, "recent": 0, "empty": 0}
        known_from, note = since, {"es": "", "en": ""}
        if on == "thing":
            found, known_from = self._past_things(doc, since, now, left)
            if when.get("change") in ("changed", "any") and known_from > since:
                note = {"es": "De antes solo se ve el último cambio de cada cosa", "en": "Before that, only the last change of each thing is known"}
        elif on == "event":
            first = self.hub.events.stats().get("first_ts") or now
            known_from = max(since, float(first))
            if known_from > since + 3600:
                note = {"es": f"El registro del Hub llega hasta el {datetime.fromtimestamp(known_from):%d/%m a las %H:%M}", "en": f"The log of the Hub goes back to {datetime.fromtimestamp(known_from):%d %b, %H:%M}"}
            events = self.hub.events.query(type=str(when.get("type") or "*"), since_ts=since, until_ts=now, limit=2000)
            for event in reversed(events):
                if not self.matches_event(doc, event):
                    continue
                if self._excused(doc, event):
                    left["recent"] += 1
                    continue
                one = self._event_input(doc, event)
                if self.meets(doc, one["held"], event) is not None:
                    left["only"] += 1
                    continue
                found += [{**one, **g} for g in (self.gather(doc, self.since_of(doc, event["ts"], since), event["ts"]) if (doc.get("with") or {}).get("from") not in (None, "event") else [{}])]
        elif on == "time":
            before = since
            for at in self.occurrences(when, since, now):
                got = self.gather(doc, self.since_of(doc, at, before), at)
                if not got:
                    left["empty"] += 1
                found += [{"trigger": {"kind": "time", "ts": at, "title": (g.get("held") or g.get("joined") or {}).get("title") or ""}, **g} for g in got]
                before = at
        elif on == "button":
            rows = [r for r in self.rows(doc.get("with") or {}, since=since, limit=limit) if self.meets(doc, r) is None] if (doc.get("with") or {}).get("from") == "selected" else []
            note = {"es": "Corre cuando lo pides", "en": "It runs when you ask"}
            return {"ok": True, "days": days, "total": 0, "manual": True, "runs": [], "could": [view_of(r) for r in rows[:12]], "could_total": len(rows), "left": left, "by_day": [], "note": note,
                    "says": {"es": f"Esta semana habría servido para {len(rows)} cosas" if rows else "Corre cuando lo pides", "en": f"It would have been of use for {len(rows)} things" if rows else "It runs when you ask"}}
        kept, last = [], -1e12
        for one in found:
            if one["trigger"]["ts"] - last < doc["cooldown_s"]:
                left["cooldown"] += 1
                continue
            last = one["trigger"]["ts"]
            kept.append(one)
        by_day: dict[str, int] = {}
        for one in kept:
            day = datetime.fromtimestamp(one["trigger"]["ts"]).strftime("%Y-%m-%d")
            by_day[day] = by_day.get(day, 0) + 1
        span = []
        cursor = datetime.fromtimestamp(since).date()
        while cursor <= datetime.fromtimestamp(now).date() and len(span) < 370:
            span.append({"day": cursor.isoformat(), "n": by_day.get(cursor.isoformat(), 0)})
            cursor += timedelta(days=1)
        shown = [self._would(doc, one) for one in kept[::-1][:limit]]
        n = len(kept)
        window = {"es": "la última semana" if days == 7 else f"los últimos {int(days)} días", "en": "the last week" if days == 7 else f"the last {int(days)} days"}
        return {"ok": True, "days": days, "total": n, "runs": shown, "left": left, "by_day": span, "known_from": iso_of(known_from), "note": note,
                "says": {"es": f"Habría corrido {n} {'vez' if n == 1 else 'veces'} en {window['es']}" if n else f"No habría corrido en {window['es']}",
                         "en": f"It would have run {n} {'time' if n == 1 else 'times'} in {window['en']}" if n else f"It would not have run in {window['en']}"}}

    def _past_things(self, doc: dict[str, Any], since: float, now: float, left: dict[str, int]) -> tuple[list[dict[str, Any]], float]:
        when, change = doc["when"], doc["when"].get("change") or "new"
        start = self.facet.watching_since()
        hits: dict[tuple[str, int], dict[str, Any]] = {}

        def add(row: dict[str, Any], stamp: float) -> None:
            if self.meets(doc, row) is not None:
                left["only"] += 1
                return
            hits.setdefault((row["uri"], int(stamp // 60)), {"trigger": {"kind": "thing", "uri": row["uri"], "title": row["title"], "app": row["app"], "ts": stamp}, "held": row})
        if change in ("new", "any"):
            for row in self._read_ahead(doc, self.rows(when, since=since, until=now, by="created", limit=2000)):
                add(row, ts_of(row["created"] or row["updated"]))
        if change in ("changed", "any"):
            logged = {}
            for uri, stamp in self.store.rows("SELECT uri, ts FROM changes WHERE ts>=? AND ts<=? AND new=0 ORDER BY ts", (since, now)):
                logged.setdefault(uri, []).append(stamp)
            for row in self._read_ahead(doc, self.rows(when, since=since, until=now, by="updated", limit=2000)):
                created, updated = ts_of(row["created"]), ts_of(row["updated"])
                stamps = logged.get(row["uri"]) or ([updated] if updated and (not created or updated - created > 60) else [])
                for stamp in stamps:
                    add(row, stamp)
        return sorted(hits.values(), key=lambda h: h["trigger"]["ts"]), max(since, start) if change in ("changed", "any") else since

    def _excused(self, doc: dict[str, Any], event: dict[str, Any]) -> bool:
        engine = getattr(self.hub, "rules", None)
        return bool(doc["when"].get("unless_recent")) and engine is not None and engine._recently_excused({"when": doc["when"]}, event)

    @staticmethod
    def occurrences(when: dict[str, Any], since: float, now: float) -> Iterable[float]:
        if when.get("date"):
            return [at for at in (once_at(when),) if since <= at <= now]
        if when.get("month_day"):
            return month_times(when, since, now)
        every = jobs.parse_every(when.get("every"))
        if every:
            at = now - (now - since) // every * every
            out = []
            while at <= now and len(out) < 2000:
                if at >= since:
                    out.append(at)
                at += every
            return out
        at = jobs.parse_at(when.get("at"))
        if not at:
            return []
        days, out = jobs.parse_days(when.get("days")), []
        cursor = datetime.fromtimestamp(since).replace(hour=at[0], minute=at[1], second=0, microsecond=0)
        while cursor.timestamp() <= now:
            if cursor.timestamp() >= since and (days is None or cursor.weekday() in days):
                out.append(cursor.timestamp())
            cursor += timedelta(days=1)
        return out

    def _would(self, doc: dict[str, Any], one: dict[str, Any]) -> dict[str, Any]:
        """One run it would have had, in the words of its steps, with what already exists of it."""
        held = one.get("held") or one.get("joined")
        out = self._brief({**one, "trigger": one["trigger"]})
        run = {"shortcut": doc.get("id") or "", "name": both(doc["name"]), "event": one.get("event"), "first": held, "held": held, "steps": [], "by": "person"}
        says = []
        for step in doc["steps"]:
            if step.get("do") in ("notify",) or step.get("do") == "hub" and step.get("tool") == "hub_notify":
                ctx = self.facet.runner.context(run)
                args = step if step["do"] == "notify" else step.get("args") or {}
                says.append(str(actions.render(args.get("title") or "", ctx)))
            elif step.get("do") == "make" and held and "already" not in out:
                got = self._made(step, held)
                if got:
                    out["already"] = view_of(got)
        if says:
            out["tells"] = [s for s in says if s]
        if one.get("things"):
            out["things"] = [view_of(r) for r in one["things"]]
        return out

    # -- what can start one ----------------------------------------------------------------------------------------------------------------------------
    def catalogue(self) -> dict[str, Any]:
        """The kinds of things there are, the events the apps publish and the names the page needs."""
        things, types = [], {}
        if self.materials is not None:
            reg = self.materials.registry()
            counted = {(r["app"], r["kind"]): r["n"] for r in self.materials.rows("SELECT app, kind, count(*) AS n FROM things GROUP BY app, kind")}
            for (app, kind), thing in reg.kinds.items():
                n = counted.get((app, kind), 0)
                things.append({"app": app, "app_name": self.facet.words().app(app), "kind": kind, "type": thing["type"], "label": thing["label"], "n": n, "formats": list(thing.get("formats") or [])})
                base = fm.split_type(thing["type"])[0]
                types[base] = types.get(base, 0) + n
            things.sort(key=lambda t: (-t["n"], t["app_name"].casefold(), t["label"]["es"].casefold()))
        observed: dict[str, dict[str, Any]] = {}
        for row in self.hub.events.counts(limit=400):
            kind = row["type"]
            if kind.startswith(QUIET_EVENTS):
                continue
            entry = observed.setdefault(kind, {"type": kind, "app": row["source"], "n": 0})
            entry["n"] += row["count"]
        for kind in EVENTS:
            observed.setdefault(kind, {"type": kind, "app": kind.split(".")[0], "n": 0})
        used = {t for r in self.hub.rules.list() for t in str((r.get("when") or {}).get("type") or "").split("|")}
        installed = {a.id for a in self.hub.apps} | {"hub", "mail", "purchases", "digest", "materials", "proposal", "night", "agora", "notify"}
        installed |= {name for name, owner in OWNERS.items() if owner in installed}                       # what an app that is now part of another says
        events = []
        for entry in observed.values():
            app = entry["app"] if entry["app"] in installed else entry["type"].split(".")[0]
            if not entry["n"] and app not in installed and entry["type"] not in used:
                continue
            said = EVENTS.get(entry["type"])
            words = entry["type"].replace(".", " ").replace("_", " ")
            events.append({**entry, "app": app, "app_name": self.facet.words().app(app) if app in installed else app, "label": {"es": said[0] if said else words, "en": said[1] if said else words}, "known": bool(said)})
        events.sort(key=lambda e: (not e["known"], -e["n"], e["type"]))
        def one(label: dict[str, str]) -> dict[str, str]:
            es, en = lower(label["es"]), lower(label["en"])
            return {"es": f"{a_an(es)} {es}", "en": _an(en)}
        for thing in things:
            thing["one"] = one(thing["label"])
        return {"ok": True, "things": things, "types": [{"type": t, "label": fm.label_of(t), "one": one(fm.label_of(t)), "n": n} for t, n in sorted(types.items(), key=lambda p: -p[1])], "events": events,
                "words": DATA_WORDS, "values": VALUE_WORDS,
                "modes": self.facet.modes(), "projects": [{"id": k, "title": v} for k, v in self.facet.projects().items()],
                "apps": [{"id": a.id, "name": self.facet.words().app(a.id)} for a in sorted(self.hub.apps, key=lambda a: a.name.casefold())],
                "words": {k: list(v) for k, v in DATA_WORDS.items()}, "folder": os.path.join(os.path.expanduser("~"), "Documents")}

    def fields(self, doc: Any) -> dict[str, Any]:
        """What the texts and the conditions of a shortcut can name, with the value it had last: ``[{path, label, value}]``."""
        doc = tidy(doc)
        rows: list[dict[str, Any]] = []
        last = next(iter(self.inputs(doc, limit=1)), None)
        held = (last or {}).get("held") or (last or {}).get("joined") or {}
        if held or doc["when"].get("on") == "thing" or (doc.get("with") or {}).get("from") in ("things", "selected"):
            for path, es, en, key in (("thing.title", "Título", "Title", "title"), ("thing.summary", "Resumen", "Summary", "summary"), ("thing.project", "Proyecto", "Project", "project"), ("thing.app", "App", "App", "app"), ("thing.text", "Texto", "Text", "")):
                value = held.get(key) if key else ""
                rows.append({"path": path, "label": {"es": es, "en": en}, "value": (value.get("title") if isinstance(value, dict) else value) or "", "from": "thing"})
        event = (last or {}).get("event")
        for key, value in ((event or {}).get("data") or {}).items():
            if not str(key).startswith("_"):
                words = {x: data_word(str(key), x) for x in ("es", "en")}
                rows.append({"path": f"event.data.{key}", "label": {x: w[:1].upper() + w[1:] for x, w in words.items()}, "value": _flat(value), "from": "event"})
        rows.append({"path": "result.title", "label": {"es": "Título de lo que sale", "en": "Title of the result"}, "value": "", "from": "result"})
        rows.append({"path": "result.text", "label": {"es": "Texto de lo que sale", "en": "Text of the result"}, "value": "", "from": "result"})
        rows.append({"path": "today", "label": {"es": "Fecha de hoy", "en": "Today's date"}, "value": datetime.now().strftime("%Y-%m-%d"), "from": "clock"})
        return {"ok": True, "fields": rows}


def _flat(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, default=str)[:300]
    return str(value)[:300]


__all__ = ["Looker", "WRITE_PRESETS", "iso_of", "ts_of"]

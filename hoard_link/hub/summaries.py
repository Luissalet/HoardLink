"""The two summaries of the day and what may interrupt between them (facet ``summaries``).

Notices keep arriving through :class:`~hoard_link.hub.notify.NotifyFacet`; this facet decides about each one and turns
the ones that wait into a short list. There is no second store and no second sender: the notices live in
``notify.db``, the schedule and the push are the digest's (:mod:`today`), and the rules are ``<data>/notice-rules.json``.

* :meth:`judge` - called by ``send`` before routing: reads the notice (:mod:`notice_rules`), adds what only the Hub
  knows (what is being used, how often the same was said, whether it was told today, what the person usually does with
  that type) and answers the lane: ``now``, ``summary`` or ``silent``.
* :meth:`compose` - the summary of a window: one line per thing with its last state, without what expired, was
  resolved, handled or silenced; more than :data:`FOLD_FROM` lines of one type become one line that unfolds.
* :meth:`act` - open, done, dismiss, snooze, mute (a rule the person can see and remove) and undo, on a line.
* ``GET /n/<id>`` - the address a desktop notification opens: notes that it was opened and goes to its place.

What the person opens or sets aside is kept per type (``notice_choices``) and shifts the lane of the types without a
fixed rule; :meth:`habits` lists what was learned and ``forget`` starts that type again.
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from datetime import datetime, timedelta
from typing import Any, Callable, Optional

from ..atomic import write_json_atomic
from ..dates import parse_when
from . import notice_rules as nr
from .facets import Facet, Reply, Request, deny_anonymous, deny_unless_hub

logger = logging.getLogger("hoard_hub.summaries")

RULES_NAME = "notice-rules.json"
DEFAULT_WINDOW_S = 24 * 3600
CARRY_S = 7 * 86400              # what waits for the person stays on the page this long
OPENED_RECENTLY_S = 2 * 3600     # an app opened from the Hub this recently counts as being used
FOLD_FROM = 5
#: Where «done» is also done: (app, topic) -> (tool, the argument that names the thing).
AT_SOURCE = {("kafka", "deadline"): ("deadline_update", "deadline")}
ACTIONS = ("open", "done", "dismiss", "snooze", "mute", "undo")
_SOLD_OUT = frozenset({"sold_out", "gone"})
_VOLATILE = re.compile(r"\b(lunes|martes|miercoles|jueves|viernes|sabado|domingo|monday|tuesday|wednesday|thursday|friday|"
                       r"saturday|sunday|hoy|manana|today|tomorrow|el|the|on|" + "|".join(nr._MONTHS) + r")\b|\d+")


def gist(topic: str, title: str, body: str) -> str:
    """The text without dates and numbers: two notices with the same gist say the same."""
    text = title if topic in ("outage", "upkeep") else f"{title} {body[:300]}"
    return " ".join(re.sub(r"[^\w ]+", " ", _VOLATILE.sub(" ", nr.fold(text))).split())


def snooze_time(value: Any, now: datetime, morning: str = "08:30", evening: str = "19:00") -> Optional[datetime]:
    """``evening`` / ``tarde``, ``tomorrow`` / ``mañana``, ``week`` / ``semana``, ``+3h``, an ISO time or epoch seconds, or
    any phrase that names a moment (``el jueves a las 5``, ``en dos horas``; a day alone is its morning)."""
    def at(day: datetime, clock: str) -> datetime:
        hour, minute = (clock or "09:00").split(":")
        return day.replace(hour=int(hour), minute=int(minute), second=0, microsecond=0) - timedelta(minutes=1)

    text = nr.fold(value) or "tomorrow"
    if text in ("evening", "tarde", "tonight"):
        when = at(now, evening)
        return when if when > now else at(now + timedelta(days=1), morning)
    if text in ("tomorrow", "manana"):
        return at(now + timedelta(days=1), morning)
    if text in ("week", "semana", "next week"):
        return at(now + timedelta(days=7 - now.weekday()), morning)
    m = re.fullmatch(r"\+(\d{1,3})\s*(m|h|d)", text)
    if m:
        return now + timedelta(**{{"m": "minutes", "h": "hours", "d": "days"}[m.group(2)]: int(m.group(1))})
    ts = nr.parse_expires(value)
    if ts:
        return datetime.fromtimestamp(ts) if ts > now.timestamp() else None
    said = parse_when(value, now=now)
    if not said or not said["at"]:
        return None
    when = at(datetime.fromisoformat(said["at"]), morning) if said["all_day"] else datetime.fromisoformat(said["at"])
    return when if when > now else None


class SummariesFacet(Facet):
    id = "summaries"
    ui_scripts = ("summaries.js",)

    def __init__(self, hub: Any, *, clock: Callable[[], float] = time.time):
        super().__init__(hub)
        self.clock = clock
        self.path = os.path.join(hub.config.data_dir, RULES_NAME)
        self._lock = threading.RLock()
        self._sig: Any = None
        self._rules: list[dict[str, Any]] = []
        self._unsubscribe: Optional[Callable[[], None]] = None
        self._load(force=True)

    def start(self) -> None:
        self._unsubscribe = self.hub.events.subscribe(self._on_event)

    def close(self) -> None:
        if self._unsubscribe:
            self._unsubscribe()
            self._unsubscribe = None

    def _facet(self, facet_id: str) -> Any:
        try:
            return self.hub.facet(facet_id)
        except Exception:  # noqa: BLE001
            return None

    @property
    def notify(self) -> Any:
        return self._facet("notify")

    # -- rules ---------------------------------------------------------------------------------------------------
    def _load(self, force: bool = False) -> None:
        with self._lock:
            try:
                st = os.stat(self.path)
                sig: Any = (st.st_mtime_ns, st.st_size)
            except OSError:
                sig = None
            if not force and sig == self._sig:
                return
            self._sig = sig
            raw: Any = {}
            if sig is not None:
                try:
                    with open(self.path, encoding="utf-8-sig") as fh:
                        raw = json.load(fh)
                except (OSError, ValueError):
                    logger.warning("%s is unreadable; the Hub's own rules apply until it is saved again", RULES_NAME)
            saved = raw.get("rules") if isinstance(raw, dict) else None
            own = {r["id"]: r for r in nr.default_rules()}
            rules: list[dict[str, Any]] = []
            for item in saved or []:
                rule, errors = nr.clean_rule(item)
                if errors or rule is None:
                    logger.warning("notice rule skipped: %s", "; ".join(errors))
                    continue
                if rule["id"] in own:
                    base = own.pop(rule["id"])
                    rule["builtin"] = True
                    if base.get("fixed"):
                        rule["fixed"] = True
                    if item.get("changed"):
                        rule["changed"] = True
                    else:                                    # the Hub's rule, as this version writes it
                        rule = {**base, "builtin": True, "enabled": rule["enabled"]}
                else:
                    rule["user"] = True
                rules.append(rule)
            for rule in own.values():                        # new with this version, or no file yet
                rules.append({**rule, "builtin": True, "enabled": True})
            self._rules = rules

    def _save(self) -> None:
        write_json_atomic(self.path, {"rules": self._rules})
        st = os.stat(self.path)
        self._sig = (st.st_mtime_ns, st.st_size)

    def rules(self) -> list[dict[str, Any]]:
        with self._lock:
            self._load()
            return json.loads(json.dumps(self._rules))

    def rules_view(self) -> dict[str, Any]:
        names = self._kind_names()
        return {"ok": True, "rules": [{**r, "text": nr.sentence(r, names)} for r in self.rules()],
                "otherwise": {"es": "Lo demás va al resumen.", "en": "Everything else goes to the summary."},
                "learned": self.habits(), "kinds": [{"id": k, "name": v} for k, v in sorted(names.items())],
                "topics": [{"id": k, "name": {"es": v[0], "en": v[1]}} for k, v in nr.TOPICS.items()],
                "lanes": list(nr.LANES), "hours": self.hours(), "interrupt": self.notify.config().get("interrupt", "rules")}

    def save_rule(self, raw: Any, *, before: Any = None) -> dict[str, Any]:
        """Add a rule or change one with the same id. ``before``: the id it goes in front of (new ones go first)."""
        raw = dict(raw) if isinstance(raw, dict) else raw
        with self._lock:
            self._load()
            if isinstance(raw, dict):
                current = next((r for r in self._rules if r["id"] == str(raw.get("id") or "").lower()), None)
                if current:
                    raw = {**{k: current[k] for k in ("name", "when", "then", "enabled") if k in current}, **raw}
                elif not raw.get("id"):
                    name = raw.get("name")
                    name = (name.get("es") or name.get("en")) if isinstance(name, dict) else name
                    slug = re.sub(r"[^a-z0-9]+", "-", nr.fold(name))[:40].strip("-") or "regla"
                    taken = {r["id"] for r in self._rules}
                    raw["id"] = next(s for s in [slug, *(f"{slug}-{n}" for n in range(2, 999))] if s not in taken)
            rule, errors = nr.clean_rule(raw)
            if errors or rule is None:
                return {"ok": False, "status": 400, "error": "; ".join(errors), "errors": errors}
            old = next((r for r in self._rules if r["id"] == rule["id"]), None)
            if old and old.get("builtin"):
                own = next(r for r in nr.default_rules() if r["id"] == rule["id"])
                rule = {**rule, "builtin": True, **({"fixed": True} if own.get("fixed") else {}),
                        **({"changed": True} if any(rule[k] != own[k] for k in ("when", "then", "name")) else {})}
            else:
                rule["user"] = True
            rest = [r for r in self._rules if r["id"] != rule["id"]]
            if before:
                at = next((i for i, r in enumerate(rest) if r["id"] == before), len(rest))
            else:
                at = self._rules.index(old) if old else 0
            rest.insert(at, rule)
            self._rules = rest
            self._save()
        self._changed()
        return {"ok": True, "rule": {**rule, "text": nr.sentence(rule, self._kind_names())}}

    def remove_rule(self, rule_id: Any) -> dict[str, Any]:
        """Remove a rule of the person; one of the Hub's goes back to how the Hub writes it, switched off."""
        rid = str(rule_id or "").strip().lower()
        with self._lock:
            self._load()
            old = next((r for r in self._rules if r["id"] == rid), None)
            if old is None:
                return {"ok": False, "status": 404, "error": f"unknown rule: {rid}"}
            if old.get("builtin"):
                own = next(r for r in nr.default_rules() if r["id"] == rid)
                self._rules = [{**own, "builtin": True, "enabled": False} if r["id"] == rid else r for r in self._rules]
            else:
                self._rules = [r for r in self._rules if r["id"] != rid]
            self._save()
        self._changed()
        return {"ok": True, "removed": rid}

    def reset_rules(self) -> dict[str, Any]:
        """The Hub's own rules as they came; the person's stay."""
        with self._lock:
            self._load()
            self._rules = [r for r in self._rules if r.get("user")] + [
                {**r, "builtin": True, "enabled": True} for r in nr.default_rules()]
            self._save()
        self._changed()
        return self.rules_view()

    def _changed(self) -> None:
        try:
            self.hub.events.emit("hub.summary.changed", {}, source="hub")
        except Exception:  # noqa: BLE001
            logger.debug("could not emit hub.summary.changed", exc_info=True)

    def _kind_names(self) -> dict[str, dict[str, str]]:
        rows = self.notify.query("SELECT kind, title, MAX(id) FROM notifications WHERE kind <> '' GROUP BY kind")
        return {r[0]: nr.kind_name(r[0], r[1]) for r in rows}

    # -- the decision ------------------------------------------------------------------------------------------------
    def judge(self, note: dict[str, Any], ts: float) -> dict[str, Any]:
        """Facts and lane of a notice about to be recorded (see :func:`notice_rules.decide`)."""
        facts = nr.read(note, datetime.fromtimestamp(ts))
        same = self.notify.query("SELECT ts, title, body, lane, held FROM notifications WHERE thing = ? AND kind = ? AND ts >= ? "
                                 "AND ts <= ? AND (held IS NULL OR held <> 'duplicate')",
                                 (facts["thing"], facts["kind"], ts - nr.REPEATS_WINDOW_S, ts))
        now_gist = gist(facts["topic"], str(note.get("title") or ""), str(note.get("body") or ""))
        window = 86400 if facts["topic"] == "outage" else nr.REPEATS_WINDOW_S      # an app that falls again tomorrow is news
        facts["repeats"] = sum(1 for r in same if ts - r[0] <= window and gist(facts["topic"], r[1], r[2]) == now_gist)
        facts["told"] = any(r[3] == "now" and r[4] is None and ts - r[0] <= nr.TOLD_WINDOW_S for r in same)
        facts["in_use"] = facts["topic"] == "outage" and self._in_use(note, facts)
        verdict = nr.decide({**note, "group": note.get("group") or ""}, facts, self.rules(), ts, self._learned(facts["kind"]))
        return {**facts, **verdict}

    def _in_use(self, note: dict[str, Any], facts: dict[str, Any]) -> bool:
        """Is the app that fell in front of the person or working for them? A full disk always is."""
        if nr.group_of(str(note.get("group") or "")) == "disk":
            return str(note.get("priority")) in ("high", "urgent")
        app_id = facts["thing"].rsplit("/", 1)[-1]
        app = self.hub.get(app_id)
        if app is None:
            return False
        modes = self._facet("modes")
        if modes is not None and app.id in modes.active_apps():
            return True
        home = self._facet("today_home")
        if home is not None:
            with home._lock:
                used = dict(home._store["apps"].get(app.id) or {})
            if used and self.clock() - float(used.get("last_ts") or 0) < OPENED_RECENTLY_S:
                return True
        try:
            if any(l.get("owner") == app.id and l.get("state") == "granted" for l in self.hub.leases.status().get("leases") or []):
                return True
            row = next((a for a in self.hub.snapshot().get("apps") or [] if a.get("id") == app.id), {})
            return bool(row.get("windows"))
        except Exception:  # noqa: BLE001 - not knowing is not «in use»
            logger.debug("in-use check failed", exc_info=True)
            return False

    # -- what is learned -----------------------------------------------------------------------------------------------
    def _choices(self, kind: str) -> list[str]:
        out: list[str] = []
        for (choice,) in self.notify.query("SELECT choice FROM notice_choices WHERE kind = ? ORDER BY id DESC LIMIT 12", (kind,)):
            if choice == "forget":
                break
            out.append(choice)
        return out

    def _learned(self, kind: str) -> dict[str, dict[str, Any]]:
        lane = nr.habit_of(self._choices(kind))
        return {kind: {"lane": lane}} if lane else {}

    def habits(self) -> list[dict[str, Any]]:
        names = self._kind_names()
        out = []
        for (kind,) in self.notify.query("SELECT DISTINCT kind FROM notice_choices"):
            choices = self._choices(kind)
            lane = nr.habit_of(choices)
            if not lane:
                continue
            opened = sum(c in ("open", "done") for c in choices)
            name = names.get(kind) or nr.kind_name(kind)
            text = {"now": ("Interrumpe si caduca: sueles abrirlo", "Interrupts when it expires: you usually open it"),
                    "summary": ("Ya no interrumpe: sueles apartarlo", "No longer interrupts: you usually set it aside"),
                    "silent": ("Solo se archiva: nunca lo abres", "Only archived: you never open it")}[lane]
            out.append({"kind": kind, "name": name, "lane": lane, "opened": opened, "dismissed": choices.count("dismiss"),
                        "text": {"es": text[0], "en": text[1]}})
        return sorted(out, key=lambda h: h["name"]["es"].lower())

    def forget(self, kind: Any) -> dict[str, Any]:
        self.notify.execute("INSERT INTO notice_choices (ts, kind, choice, notice) VALUES (?, ?, 'forget', 0)", (self.clock(), str(kind or "")))
        self._changed()
        return {"ok": True, "kind": str(kind or ""), "learned": self.habits()}

    # -- digest items that never were notices --------------------------------------------------------------------------
    def _on_event(self, ev: dict[str, Any]) -> None:
        """``digest.item`` events of the rules and the apps join the notices, so a summary reads one place."""
        if ev.get("type") != "digest.item":
            return
        d = ev.get("data") or {}
        title = str(d.get("title") or "").strip()
        if d.get("notice") or not title:
            return
        app = str(d.get("app") or "")
        if not app:
            rule = self.hub.rules.get(str(d.get("_via_rule") or "")) if d.get("_via_rule") else None
            head = str(((rule or {}).get("when") or {}).get("type") or "").split(".", 1)[0]
            app = head if self.hub.get(head) is not None else str(ev.get("source") or "hub")
        group = str(d.get("kind") or "news").strip().lower()
        try:
            self.notify.record_item(title, str(d.get("body") or d.get("watch") or ""), app=app, group=group, url=str(d.get("url") or ""),
                                    sphere=str(d.get("sphere") or "") or None, ts=float(ev.get("ts") or self.clock()))
        except Exception:  # noqa: BLE001 - the event stays in the bus
            logger.warning("a digest item could not join the notices", exc_info=True)

    # -- the summary ------------------------------------------------------------------------------------------------------
    def hours(self) -> list[dict[str, Any]]:
        spheres = self._facet("spheres")
        return [{"sphere": s["id"], "name": s["name"], "enabled": bool((s.get("digest") or {}).get("enabled")),
                 "morning": (s.get("digest") or {}).get("at") or "", "evening": (s.get("digest") or {}).get("evening") or "",
                 "days": (s.get("digest") or {}).get("days") or "daily"} for s in (spheres.list() if spheres else [])]

    def set_hours(self, sphere: Any, morning: Any = None, evening: Any = None, enabled: Any = None) -> dict[str, Any]:
        spheres = self._facet("spheres")
        sphere = str(sphere or (spheres.active() if spheres else "")).strip().lower()
        current = spheres.get(sphere) if spheres else None
        if current is None:
            return {"ok": False, "status": 404, "error": f"unknown sphere: {sphere}"}
        digest = dict(current["digest"])
        for key, value in (("at", morning), ("evening", evening), ("enabled", enabled)):
            if value is not None:
                digest[key] = value
        res = spheres.upsert({"id": sphere, "digest": digest})
        if res.get("ok"):
            today = self._facet("today")
            if today is not None and today._jobs_wanted():
                today._ensure_jobs()
            self._changed()
            return {"ok": True, "hours": self.hours()}
        return res

    def _since(self, sphere: Optional[str]) -> float:
        today = self._facet("today")
        last = today._last_digest(sphere) if today is not None else None
        return float((last or {}).get("ts") or 0) or self.clock() - DEFAULT_WINDOW_S

    def compose(self, sphere: Optional[str] = None, *, since: Optional[float] = None, page: bool = False,
                agenda: Optional[list[dict[str, Any]]] = None, agenda_apps: Any = (), settle: bool = False) -> dict[str, Any]:
        """The lines of a window. ``page`` keeps on screen what still waits from the last days and the last summary;
        ``agenda`` (items the same text already lists) avoids saying a deadline twice, and an app of ``agenda_apps``
        that no longer lists it means it is done. ``settle`` writes down what was found resolved."""
        now = self.clock()
        last = self._since(sphere)
        start = float(since) if since is not None else (min(last, now - DEFAULT_WINDOW_S) if page else last)
        reach = min(start, now - CARRY_S) if page else start
        rows = [r for r in self.notify.window(reach, now) if sphere is None or r["sphere"] == sphere]
        things: dict[str, list[dict[str, Any]]] = {}
        for r in rows:
            if r["held"] == "duplicate" or r["group"] in ("digest", "test", "rate-summary"):
                continue
            things.setdefault(r["thing"] or f"n{r['id']}", []).append(r)
        counts = {"notices": sum(len(v) for v in things.values()), "silenced": 0, "handled": 0, "expired": 0, "resolved": 0,
                  "interrupted": sum(1 for r in rows if r["lane"] == "now" and r["held"] is None and r["ts"] > start)}
        lines: list[dict[str, Any]] = []
        for group in things.values():
            group.sort(key=lambda r: r["id"])
            line = self._line(group, start, now, page, counts)
            if line is None:
                continue
            why = self._settled(line, agenda, agenda_apps)
            if why:
                counts["resolved"] += 1
                if settle and why == "resolved":
                    self.notify.close_notices(line["ids"], "resolved", now)
                continue
            lines.append(line)
        lines = self._merge_arrivals(lines)
        counts["lines"] = len(lines)
        order = list(nr.SECTIONS)
        habit: dict[str, float] = {}

        def rank(line: dict[str, Any]) -> tuple:
            if line["kind"] not in habit:
                seen = self._choices(line["kind"])
                habit[line["kind"]] = -sum(1 if c in ("open", "done") else -1 for c in seen) if seen else 0
            return (order.index(line["section"]), {"urgent": 0, "high": 1, "normal": 2, "low": 3}.get(line["priority"], 2),
                    line["expires"] or 9e12, habit[line["kind"]], -line["ts"])

        lines.sort(key=rank)
        sections = []
        for key in order:
            mine = self._fold_kinds([line for line in lines if line["section"] == key])
            if mine:
                es, en = nr.SECTIONS[key]
                sections.append({"id": key, "name": {"es": es, "en": en}, "lines": mine})
        return {"ok": True, "sphere": sphere or "all", "since": start, "until": now, "last_sent": last, "counts": counts, "sections": sections}

    def last(self, sphere: Optional[str] = None) -> dict[str, Any]:
        """The last digest sent and what interrupted since yesterday and still matters: not opened, settled nor expired."""
        now, today = self.clock(), self._facet("today")
        kept = today._last_digest(sphere) if today is not None else None
        digest = None
        if kept and kept.get("file"):
            try:
                with open(kept["file"], encoding="utf-8") as fh:
                    digest = {k: v for k, v in json.load(fh).items() if k in ("sphere", "part", "date", "ts", "title", "markdown", "summary")}
                digest["sent"] = bool(kept.get("sent"))
            except (OSError, ValueError):
                digest = {k: kept.get(k) for k in ("ts", "date", "title", "sent")}
        told = [line for section in self.compose(sphere, since=now - DEFAULT_WINDOW_S)["sections"] for shown in section["lines"]
                for line in shown.get("children") or [shown] if line["told"]]
        return {"ok": True, "sphere": sphere or "all", "digest": digest, "interrupting": {"count": len(told), "lines": told}}

    def _line(self, group: list[dict[str, Any]], start: float, now: float, page: bool, counts: dict[str, int]) -> Optional[dict[str, Any]]:
        last = group[-1]
        if last["closed_ts"]:
            counts["handled"] += 1
            return None
        if last["snooze_until"] and last["snooze_until"] > now:
            return None
        back = bool(last["snooze_until"]) and last["snooze_until"] > start
        current = [r for r in group if not r["closed_ts"]]
        spoken = [r for r in current if r["lane"] == "summary" or r["held"] in ("quiet", "mode", "rate", "digest")
                  or (r["lane"] == "now" and r["held"] is None and not r["opened_ts"])]
        if not spoken:
            counts["silenced"] += len(group) if any(r["ts"] > start for r in group) else 0
            return None
        facts = nr.TOPICS.get(last["topic"]) or nr.TOPICS["other"]
        fresh = any(r["ts"] > start for r in spoken)
        if not fresh and not back and not (page and facts[2] == "waiting"):
            return None
        if last["expires"] is not None and last["expires"] < now:
            counts["expired"] += 1
            return None
        told = all(r["lane"] == "now" and r["held"] is None for r in spoken)
        if told and not facts[3]:
            return None
        app = self.hub.get(last["app"])
        section = "due" if last["expires"] is not None and last["expires"] - now <= 26 * 3600 else facts[2]
        return {"id": last["id"], "ids": [r["id"] for r in current], "app": last["app"], "app_name": app.name if app else ("Hub" if last["app"] == "hub" else last["app"]),
                "sphere": last["sphere"], "kind": last["kind"], "kind_name": nr.kind_name(last["kind"], last["title"]),
                "topic": last["topic"], "thing": last["thing"], "section": section, "priority": last["priority"],
                "title": last["title"], "detail": last["body"], "ts": last["ts"], "count": len(current), "expires": last["expires"],
                "url": last["url"], "action": {"es": facts[3], "en": facts[4]} if facts[3] else None,
                "told": told, "snoozed": back, "opened": bool(last["opened_ts"]), "new": last["ts"] > self._since(last["sphere"])}

    def _settled(self, line: dict[str, Any], agenda: Optional[list[dict[str, Any]]], agenda_apps: Any) -> str:
        """``resolved`` when the thing is over (asked where it lives), ``agenda`` when the agenda already says it."""
        topic, tail = line["topic"], line["thing"].split("/", 1)[-1]
        try:
            if topic == "outage" and "incident/" in line["thing"]:
                app = self.hub.get(line["thing"].rsplit("/", 1)[-1])
                rows = self.hub.snapshot().get("apps") or [] if app is not None else []     # shared with the page: one probe for all
                if any(a.get("id") == app.id and a.get("state") == "running" for a in rows):
                    return "resolved"
            elif topic == "decision":
                m = re.search(r"(\d+)$", tail)
                agora = self._facet("agora")
                if m and agora is not None:
                    row = agora.store.db.one("SELECT status FROM threads WHERE id=?", (int(m.group(1)),))
                    if row is not None and row["status"] != "escalated":
                        return "resolved"
            elif topic == "store":
                m = re.match(r"purchase:(\d+)", tail)
                buys = self._facet("purchases")
                p = buys.get_purchase(int(m.group(1))) if m and buys is not None else None
                if p and (p.get("stage") in ("stored", "closed") or "homehoard" in (p.get("refs") or {})):
                    return "resolved"
            elif topic == "deadline" and agenda is not None:
                name = nr.fold(line["title"].split(":", 1)[-1])
                for item in agenda:
                    title = nr.fold(item.get("title"))
                    if (line["url"] and item.get("url") == line["url"]) or (title and (title in name or name in title)):
                        return "agenda"
                if line["app"] in agenda_apps:
                    return "resolved"
            elif topic == "job_failed":
                name = nr.fold(line["title"].split(":", 1)[-1])
                app = tail.split(":", 1)[0]
                for ev in self.hub.events.query(type=f"{app}.job.done", since_ts=line["ts"], limit=100):
                    title = nr.fold((ev.get("data") or {}).get("title"))
                    if title and title == name:
                        return "resolved"
        except Exception:  # noqa: BLE001 - a source that does not answer leaves the line where it was
            logger.debug("could not ask whether %s is over", line["thing"], exc_info=True)
        return ""

    @staticmethod
    def _merge_arrivals(lines: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """The parcel that says «delivered» and the purchase that asks where to keep it are one line."""
        def name(line: dict[str, Any]) -> str:
            text = nr.fold(line["title"])
            text = re.sub(r"^(entregado|delivered): |^ha llegado |( \(\+\d+\))?\. ¿?donde lo guardas\?$|( \(\+\d+\))? has arrived\..*$", "", text)
            return re.sub(r" \(\+\d+\)", "", text)

        store = {name(line): line for line in lines if line["topic"] == "store"}
        out = []
        for line in lines:
            if line["topic"] == "parcel" and line["kind"].endswith("/delivered"):
                mine = name(line)
                match = next((s for n, s in store.items() if min(len(n), len(mine)) >= 6 and (n in mine or mine in n)), None)
                if match is not None:
                    match["ids"] = [*match["ids"], *line["ids"]]
                    continue
            out.append(line)
        return out

    @staticmethod
    def _fold_kinds(lines: list[dict[str, Any]]) -> list[dict[str, Any]]:
        per: dict[str, list[dict[str, Any]]] = {}
        for line in lines:
            per.setdefault(line["kind"], []).append(line)
        out, done = [], set()
        for line in lines:
            mine = per[line["kind"]]
            if len(mine) < FOLD_FROM:
                out.append(line)
            elif line["kind"] not in done:
                done.add(line["kind"])
                name = line["kind_name"]
                out.append({**line, "ids": [i for m in mine for i in m["ids"]], "folded": True, "children": mine, "count": len(mine),
                            "title": {"es": f"{name['es']}: {len(mine)}", "en": f"{name['en']}: {len(mine)}"},
                            "detail": " · ".join(re.sub(r"^[^:]{1,40}: ", "", m["title"]) for m in mine[:3]), "url": "", "action": None,
                            "expires": min((m["expires"] for m in mine if m["expires"]), default=None)})
        return out

    @staticmethod
    def markdown(summary: dict[str, Any], lang: str, limit: int = 8) -> str:
        """The sections as the digest's text: a short line per thing, the folded ones with their number."""
        out = []
        for sec in summary["sections"]:
            body = []
            for line in sec["lines"][:limit]:
                title = line["title"][lang] if isinstance(line["title"], dict) else line["title"]
                when = datetime.fromtimestamp(line["expires"]) if line["expires"] and sec["id"] == "due" else None
                tail = f" · {line['app_name']}" + (f" · {'hasta las' if lang == 'es' else 'until'} {when:%H:%M}"
                                                   if when and (when.hour, when.minute) != (23, 59) else "")
                body.append(f"- {title}{tail}")
                if line.get("folded"):
                    body[-1] += f" ({line['detail'][:160]})"
            more = len(sec["lines"]) - limit
            if more > 0:
                body.append(f"- …y {more} más" if lang == "es" else f"- …and {more} more")
            out.append(f"## {sec['name'][lang]}\n" + "\n".join(body))
        return "\n\n".join(out)

    # -- acting on a line ----------------------------------------------------------------------------------------------------
    def act(self, ids: Any, action: Any, *, until: Any = None) -> dict[str, Any]:
        """``open`` | ``done`` | ``dismiss`` | ``snooze`` (``until``) | ``mute`` (this type from now on) | ``undo``."""
        action = str(action or "").strip().lower()
        if action not in ACTIONS:
            return {"ok": False, "status": 400, "error": f"action: one of {', '.join(ACTIONS)}"}
        ids = [ids] if isinstance(ids, (int, str)) else ids
        clean = [int(i) for i in ids or [] if str(i).isdigit()][:2000]
        rows = self.notify.by_ids(clean)
        if not rows:
            return {"ok": False, "status": 404, "error": "no such notice"}
        now, kinds = self.clock(), sorted({r["kind"] for r in rows if r["kind"]})
        out: dict[str, Any] = {"ok": True, "action": action, "ids": [r["id"] for r in rows], "kinds": kinds}
        marks = ",".join("?" * len(rows))
        got = [r["id"] for r in rows]
        if action in ("done", "undo"):
            source = self._at_source(rows, action)
            if source:
                out["source"] = source
        if action == "undo":
            self.notify.execute(f"UPDATE notifications SET closed_ts = NULL, closed_how = '', snooze_until = NULL WHERE id IN ({marks})", got)
            self.notify.execute(f"DELETE FROM notice_choices WHERE notice IN ({marks}) AND choice <> 'open'", got)
            for kind in kinds:
                rid = self._mute_id(kind)
                if any(r["id"] == rid for r in self.rules()):
                    self.remove_rule(rid)
        elif action == "snooze":
            hours = next((h for h in self.hours() if h["sphere"] == rows[-1]["sphere"]), {})
            when = snooze_time(until, datetime.fromtimestamp(now), hours.get("morning") or "08:30", hours.get("evening") or "19:00")
            if when is None:
                return {"ok": False, "status": 400, "error": "until: evening, tomorrow, week, +3h or a future time"}
            self.notify.execute(f"UPDATE notifications SET snooze_until = ?, seen = 1 WHERE id IN ({marks})", [when.timestamp(), *got])
            out["until"] = when.timestamp()
        elif action == "open":
            self.notify.execute(f"UPDATE notifications SET opened_ts = ?, seen = 1 WHERE id IN ({marks})", [now, *got])
            out["url"] = rows[-1]["url"]
        else:
            how = "done at source" if (out.get("source") or {}).get("ok") else {"mute": "muted"}.get(action, action)
            self.notify.close_notices(got, how, now)
            if action == "mute":
                for kind in kinds:
                    name = self._kind_names().get(kind) or nr.kind_name(kind)
                    self.save_rule({"id": self._mute_id(kind), "name": {"es": f"Silenciado: {name['es']}", "en": f"Muted: {name['en']}"},
                                    "when": {"kind": [kind]}, "then": "silent"})
                    self.notify.execute("UPDATE notifications SET closed_ts = ?, closed_how = 'muted', seen = 1 WHERE kind = ? AND closed_ts IS NULL",
                                        (now, kind))
        if action in ("open", "done", "dismiss"):
            for kind in kinds:                                # one choice per line, however many notices it gathers
                newest = max(r["id"] for r in rows if r["kind"] == kind)
                self.notify.execute("INSERT INTO notice_choices (ts, kind, choice, notice) VALUES (?, ?, ?, ?)", (now, kind, action, newest))
        self._changed()
        return out

    def _at_source(self, rows: list[dict[str, Any]], action: str) -> Optional[dict[str, Any]]:
        """A deadline that is done is done in its own app too (a repeating one moves to its next date there), and undoing
        opens it again. ``{app, ok, error?}``, or None when the thing has nowhere else to be settled."""
        row = rows[-1]
        tool, name = AT_SOURCE.get((row["app"], row["topic"]), ("", ""))
        thing = row["thing"].split("/", 1)[-1]
        if not tool or not re.fullmatch(r"[A-Za-z]_\w+", thing) or (action == "undo" and row["closed_how"] != "done at source"):
            return None
        args = {name: thing, "state": "done"}
        if action == "undo":
            args = {name: thing, "state": "open"}
            if row["expires"] is not None:
                args["date"] = datetime.fromtimestamp(row["expires"]).strftime("%Y-%m-%d")
        res = self.hub.call_app(row["app"], tool, args, caller="hub", timeout=15.0)
        return {"app": row["app"], "ok": bool(res.get("ok")), **({} if res.get("ok") else {"error": str(res.get("error") or "no answer")[:200]})}

    @staticmethod
    def _mute_id(kind: str) -> str:
        return ("mute-" + re.sub(r"[^a-z0-9]+", "-", nr.fold(kind)).strip("-"))[:64]

    # -- what the rules would have done -------------------------------------------------------------------------------------
    def replay(self, days: float = 7, sample: int = 0) -> dict[str, Any]:
        """The notices of the last days through the rules as they are now, without touching anything: how many
        interrupted, how many would have, and how many summary lines would be left."""
        now = self.clock()
        days = max(0.04, min(float(days or 7), 365))
        rows = self.notify.window(now - (days + 14) * 86400, now)
        rules, learned = self.rules(), {}
        said: dict[tuple[str, str], list[tuple[float, str]]] = {}
        told: dict[tuple[str, str], float] = {}
        before, lanes, per_rule, examples = 0, {lane: 0 for lane in nr.LANES}, {}, {lane: [] for lane in nr.LANES}
        things: set[tuple[str, int]] = set()
        total = 0
        for r in rows:
            if r["held"] == "duplicate" or r["group"] in ("digest", "test"):
                continue
            facts = nr.read({**r, "expires": None}, datetime.fromtimestamp(r["ts"]))
            key, text = (facts["thing"], facts["kind"]), gist(facts["topic"], r["title"], r["body"])
            window = 86400 if facts["topic"] == "outage" else nr.REPEATS_WINDOW_S
            past = said.setdefault(key, [])
            facts.update(repeats=sum(1 for t, g in past if g == text and r["ts"] - t <= window), in_use=r["rule"] == "outage",
                         told=r["ts"] - told.get(key, 0) <= nr.TOLD_WINDOW_S)
            past.append((r["ts"], text))
            if facts["kind"] not in learned:
                learned.update({facts["kind"]: {}, **self._learned(facts["kind"])})
            verdict = nr.decide(r, facts, rules, r["ts"], {k: v for k, v in learned.items() if v})
            if verdict["lane"] == "now":
                told[key] = r["ts"]
            if r["ts"] < now - days * 86400:
                continue
            total += 1
            before += r["held"] is None and any(c.get("ok") for c in r["channels"])     # recorded without a channel disturbed nobody
            lanes[verdict["lane"]] += 1
            per_rule[verdict["rule"] or "summary"] = per_rule.get(verdict["rule"] or "summary", 0) + 1
            if verdict["lane"] == "summary":
                things.add((facts["thing"], int((r["ts"] - 13 * 3600) // 43200)))
            if sample:
                examples[verdict["lane"]].append({"id": r["id"], "ts": r["ts"], "app": r["app"], "title": r["title"], "why": verdict["why"]})
        return {"ok": True, "days": days, "notices": total, "interrupted_before": before, "interrupt": lanes["now"], "summary": lanes["summary"],
                "silent": lanes["silent"], "summary_lines": len(things), "by_rule": dict(sorted(per_rule.items(), key=lambda kv: -kv[1])),
                **({"examples": {lane: v[-sample:] for lane, v in examples.items()}} if sample else {})}

    def explain(self, notice_id: Any) -> dict[str, Any]:
        """Why a notice interrupted, waited or was archived, and what the rules say about it now."""
        rows = self.notify.by_ids([int(notice_id)]) if str(notice_id).isdigit() else []
        if not rows:
            return {"ok": False, "status": 404, "error": "no such notice"}
        r = rows[0]
        now = nr.decide(r, {**nr.read({**r, "expires": None}, datetime.fromtimestamp(r["ts"])), "repeats": 0, "told": False,
                            "in_use": r["rule"] == "outage"}, self.rules(), r["ts"], self._learned(r["kind"]))
        rule = next((x for x in self.rules() if x["id"] == (r["rule"] or now["rule"])), None)
        return {"ok": True, "notice": r, "then": {"lane": r["lane"], "rule": r["rule"], "held": r["held"]}, "now": now,
                "text": nr.sentence(rule, self._kind_names()) if rule else {"es": "Lo demás va al resumen.", "en": "Everything else goes to the summary."}}

    # -- HTTP ---------------------------------------------------------------------------------------------------------------------
    def _sphere(self, value: Any) -> Optional[str]:
        s = str(value or "").strip().lower()
        if s in ("all", "*"):
            return None
        spheres = self._facet("spheres")
        return s or (spheres.active() if spheres else None)

    def get(self, req: Request) -> Optional[Any]:
        if req.path.startswith("/n/"):
            return self._visit(req.path[3:])
        if not (req.path == "/api/summary" or req.path.startswith("/api/summary/")):
            return None
        denied = deny_anonymous(req)
        if denied:
            return denied
        if req.path == "/api/summary":
            return {**self.compose(self._sphere(req.q("sphere")), page=True), "hours": self.hours()}
        if req.path == "/api/summary/last":
            return self.last(self._sphere(req.q("sphere")))
        if req.path == "/api/summary/rules":
            return self.rules_view()
        if req.path == "/api/summary/replay":
            return self.replay(float(req.q("days") or 7), req.q_int("sample", 0))
        if req.path == "/api/summary/explain":
            return self.explain(req.q("id"))
        return None

    def _visit(self, tail: str) -> Reply:
        rows = self.notify.by_ids([int(tail)]) if tail.isdigit() else []
        home = "/#hub/summaries"
        if not rows:
            return Reply(status=302, body=b"", headers={"Location": home})
        self.act([rows[0]["id"]], "open")
        url = rows[0]["url"]
        return Reply(status=302, body=b"", headers={"Location": url if url.startswith(("http://", "https://")) else home})

    def post(self, req: Request) -> Optional[Any]:
        if not req.path.startswith("/api/summary/"):
            return None
        denied = deny_unless_hub(req)
        if denied:
            return denied
        body = req.body or {}
        if req.path == "/api/summary/act":
            return self.act(body.get("ids") if body.get("ids") is not None else body.get("id"), body.get("action"), until=body.get("until"))
        if req.path == "/api/summary/hours":
            return self.set_hours(body.get("sphere"), body.get("morning"), body.get("evening"), body.get("enabled"))
        if req.path == "/api/summary/rules":
            if body.get("reset"):
                return self.reset_rules()
            if body.get("remove"):
                return self.remove_rule(body["remove"])
            if body.get("forget"):
                return self.forget(body["forget"])
            return self.save_rule(body.get("rule"), before=body.get("before"))
        return None

    # -- tools --------------------------------------------------------------------------------------------------------------------
    @classmethod
    def tools(cls) -> list[dict[str, Any]]:
        sphere = {"type": "string", "description": "Sphere id or 'all'. Default: the active one."}
        return [
            {"name": "hub_summary",
             "description": "What is pending in the notices, one line per thing / resumen de avisos, qué me he perdido, qué espera.\n"
                            "Sections (expires, waiting for you, parcels, shopping, money, work, news…) with the last state of each thing; "
                            "expired, resolved and silenced ones are left out. Each line has ids for hub_summary_act. The morning and "
                            "evening pushes are hub_today_digest. Keywords: resumen, avisos, novedades, digest.",
             "inputSchema": {"type": "object", "properties": {"sphere": sphere}, "additionalProperties": False},
             "annotations": {"readOnlyHint": True}},
            {"name": "hub_summary_act",
             "description": "Handle a line of the summary: done, dismiss, snooze, mute its type, undo / hecho, apartar, posponer, silenciar.\n"
                            "mute adds a visible rule for that type; undo reopens the line and removes it.",
             "inputSchema": {"type": "object", "properties": {
                 "ids": {"type": "array", "items": {"type": "integer"}, "description": "The line's ids."},
                 "action": {"type": "string", "enum": list(ACTIONS)},
                 "until": {"type": "string", "description": "For snooze: evening, tomorrow, week, +3h, an ISO time or words (el jueves a las 5, in two hours)."}},
                 "required": ["ids", "action"], "additionalProperties": False}},
            {"name": "hub_summary_rules",
             "description": "Which notices interrupt, wait for the summary or are only archived: read or change the rules / qué me interrumpe.\n"
                            "Without arguments lists the ordered rules as sentences and what was learned. rule adds or changes one: "
                            "{id?, name, when: {topic|app|kind|words|priority: [...], expires_within_h, action, in_use, repeats}, then: now|summary|silent}. "
                            "Also sets the hours of the two summaries.",
             "inputSchema": {"type": "object", "properties": {
                 "rule": {"type": "object"}, "before": {"type": "string", "description": "Put the rule in front of this one."},
                 "remove": {"type": "string", "description": "Id of the rule to remove."},
                 "forget": {"type": "string", "description": "Type whose learned habit is dropped."},
                 "sphere": sphere, "morning": {"type": "string", "description": "HH:MM of the morning summary."},
                 "evening": {"type": "string", "description": "HH:MM of the evening one, empty for none."}},
                 "additionalProperties": False}},
            {"name": "hub_summary_replay",
             "description": "Pass the notices of the last days through the current rules: how many would interrupt / prueba las reglas de avisos.\n"
                            "Read only. sample adds that many examples of each lane.",
             "inputSchema": {"type": "object", "properties": {"days": {"type": "number", "default": 7}, "sample": {"type": "integer", "default": 0}},
                             "additionalProperties": False},
             "annotations": {"readOnlyHint": True}},
        ]

    def handlers(self) -> dict[str, Callable[[dict[str, Any]], Any]]:
        def rules(a: dict[str, Any]) -> Any:
            if a.get("morning") is not None or a.get("evening") is not None:
                res = self.set_hours(a.get("sphere"), a.get("morning"), a.get("evening"))
                if not res.get("ok") or not any(a.get(k) for k in ("rule", "remove", "forget")):
                    return res
            if a.get("remove"):
                return self.remove_rule(a["remove"])
            if a.get("forget"):
                return self.forget(a["forget"])
            if a.get("rule"):
                return self.save_rule(a["rule"], before=a.get("before"))
            return self.rules_view()

        return {"hub_summary": lambda a: self.compose(self._sphere(a.get("sphere")), page=True),
                "hub_summary_act": lambda a: self.act(a.get("ids"), a.get("action"), until=a.get("until")),
                "hub_summary_rules": rules,
                "hub_summary_replay": lambda a: self.replay(a.get("days") or 7, int(a.get("sample") or 0))}

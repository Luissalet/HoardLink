"""What each ambient view says: one small answer per view, already chosen and in the order it is read.

They are read from two metres away, so each one is a handful of lines and never a list to go through. Nothing in them
changes by itself: times go as epoch and the page writes them, so an answer equal to the last one paints nothing.
Everything is read from what other facets keep; an app that is off is said to be off, and nobody starts it from here."""

from __future__ import annotations

import base64
import binascii
import logging
from datetime import datetime, timedelta
from typing import Any, Callable, Optional

from .config import system_language
from .contract import app_request, call_app

logger = logging.getLogger("hoard_hub.screens")


def spanish(hub: Any) -> bool:
    lang = str(getattr(hub.config, "language", "auto") or "auto").lower()
    return (lang if lang in ("es", "en") else system_language()) == "es"


def epoch(value: Any) -> Optional[float]:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value) if value else None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _facet(hub: Any, name: str, ask: Callable[[Any], Any], default: Any) -> Any:
    """What a facet answers, or ``default`` when it is missing or fails: one source less never empties a view."""
    facet = hub.facet(name)
    if facet is None:
        return default
    try:
        return ask(facet)
    except Exception:  # noqa: BLE001
        logger.warning("the %s facet did not answer an ambient view", name, exc_info=True)
        return default


def _ask(hub: Any, app_id: str, path: str) -> tuple[bool, Any]:
    app = hub.get(app_id)
    if app is None:
        return False, None
    status, body = app_request(hub.reachable(app), "GET", path, timeout=6.0)
    return status == 200 and isinstance(body, dict), body


# -- the day -----------------------------------------------------------------------------------------------------------
def day(hub: Any, params: dict[str, str], now: float) -> dict[str, Any]:
    """What expires, what has an hour today and what waits, in that order."""
    es = spanish(hub)
    summary = _facet(hub, "summaries", lambda f: f.compose(f._sphere(params.get("sphere")), page=True), {})
    lines: list[dict[str, Any]] = []
    for section in summary.get("sections") or []:
        for line in section.get("lines") or []:
            title = line.get("title")
            if isinstance(title, dict):
                title = title.get("es" if es else "en") or ""
            lines.append({"section": section["id"], "title": str(title), "app": line.get("app_name") or line.get("app") or "", "app_id": line.get("app") or "",
                          "until": line.get("expires"), "detail": str(line.get("detail") or "")[:120], "n": line.get("count") or 1})
    today = datetime.fromtimestamp(now).date()
    agenda = _facet(hub, "today", lambda f: f.agenda(today.isoformat(), (today + timedelta(days=1)).isoformat()), {})
    events = []
    for item in agenda.get("items") or []:
        text = str(item.get("start") or "")
        start, end = epoch(text), epoch(item.get("end"))
        whole = bool(item.get("all_day")) or len(text) <= 10
        if start is None or item.get("done") or (not whole and ((end or start + 1800) <= now)):
            continue                                        # done, or over: without an end, half an hour after it starts
        day_of = datetime.fromtimestamp(start).date()
        running = not whole and start <= now and bool(end)
        events.append({"title": str(item.get("title") or ""), "at": None if whole or day_of < today else start, "tomorrow": day_of > today,
                       "until": end if running and datetime.fromtimestamp(end).date() == today else None,
                       "app": item.get("app_name") or item.get("app") or ""})
    names = {e["title"].casefold() for e in events}
    due = [line for line in lines if line["section"] == "due" and line["title"].casefold() not in names]
    rest = [line for line in lines if line["section"] not in ("due", "system", "other")]
    return {"ok": True, "due": due[:4], "events": sorted(events, key=lambda e: (e["tomorrow"], e["at"] or 0))[:6], "rest": rest[:6],
            "more": max(0, len(lines) - len(due[:4]) - len(rest[:6]))}


# -- the desk ----------------------------------------------------------------------------------------------------------
def desk(hub: Any, params: dict[str, str], now: float) -> dict[str, Any]:
    """The last things touched, with their picture, and what waits for a decision."""
    modes = hub.facet("modes")
    home = modes.active()["home"] if modes is not None else {}
    found = _facet(hub, "materials", lambda f: f.things(limit=60), {})
    things = [t for t in found.get("things") or [] if (not home.get("types") or t["type"] in home["types"]) and (not home.get("apps") or t["app"] in home["apps"])]
    night = _facet(hub, "night", lambda f: f.deliveries(), {})
    pieces = [p for p in night.get("pieces") or [] if p.get("state") == "ready"]
    waits = [{"title": str(p.get("title") or ""), "from": "night"} for p in pieces]
    waits += [{"title": str(t["title"]), "from": "stale"} for t in things if t.get("stale")][:3]
    return {"ok": True, "things": [{"uri": t["uri"], "title": t["title"], "app": t["app_name"], "type": t["type"], "kind": t["type_label"], "summary": t["summary"],
                                    "at": epoch(t["updated"]), "aspect": t["aspect"], "revision": t["revision"]} for t in things[:9]],
            "waits": waits[:4], "waiting": len(waits)}


# -- Faustus -----------------------------------------------------------------------------------------------------------
def faustus(hub: Any, params: dict[str, str], now: float) -> dict[str, Any]:
    """The turns in progress, the ones stopped waiting for an answer, and the work of the apps."""
    status, body = _facet(hub, "agora_console", lambda f: f._faustus_session_request("GET", "/api/chat/activity"), (None, None))
    up = status == 200 and isinstance(body, dict)
    body = body if up else {}
    workers, details, queued = (body.get(k) if isinstance(body.get(k), dict) else {} for k in ("workers", "details", "queued"))
    turns = []
    for session in body.get("running") or []:
        if session in workers:
            continue                                        # it is part of the turn that sent it
        d = details.get(session) or {}
        turns.append({"id": session, "title": str(d.get("label") or "").strip(), "since": epoch(d.get("started_at")), "phase": str(d.get("phase_canonical") or d.get("phase") or ""),
                      "queued": queued.get(session) or 0, "helpers": sum(1 for w in workers.values() if (w or {}).get("parent") == session)})
    asks = 0
    if up:
        status, questions = _facet(hub, "agora_console", lambda f: f._faustus_session_request("GET", "/api/questions"), (None, None))
        rows = (questions or {}).get("questions") if status == 200 and isinstance(questions, dict) else []
        asks = sum(1 for q in rows or [] if now - (epoch(q.get("opened_at")) or now) < 86400 and not str(q.get("session") or "").startswith("mcp:"))
    jobs = _facet(hub, "worktrack", lambda f: f.active(), [])
    names = {a.id: a.name for a in hub.apps}
    return {"ok": True, "up": up, "turns": turns[:5], "more": max(0, len(turns) - 5), "asks": asks + len(body.get("awaiting_approval") or []),
            "jobs": [{"title": str(j.get("title") or j.get("kind") or ""), "app": names.get(j["app"], j["app"]), "app_id": j["app"], "since": j.get("started_ts") or j.get("queued_ts"),
                      "progress": round(float(j["progress"]), 2) if isinstance(j.get("progress"), (int, float)) else None, "state": j["status"]} for j in jobs[-6:]]}


# -- the Sparks ----------------------------------------------------------------------------------------------------------
def sparks(hub: Any, params: dict[str, str], now: float) -> dict[str, Any]:
    """Each machine with what it has loaded, how full and how hot it is; and the model that is answering."""
    up, body = _ask(hub, "prometheus", "/api/overview")
    if not up:
        return {"ok": True, "up": False, "nodes": []}
    levels = {s.get("id"): s.get("level") for s in (body.get("thermal") or {}).get("sparks") or []}
    nodes = []
    for n in body.get("nodes") or []:
        memory, gpu = n.get("memory") or {}, n.get("gpu") or {}
        total = memory.get("total") or 0
        # Rounded to what is seen from afar: a figure that dances is a screen that repaints for nothing.
        nodes.append({"id": n["id"], "name": n.get("name") or n["id"], "online": bool(n.get("online")), "power": n.get("power_state") or "",
                      "memory": round((memory.get("used") or 0) / total * 20) / 20 if total else None, "gpu": round((gpu.get("util") or 0) / 10) * 10,
                      "temp": round((gpu.get("temp_c") or gpu.get("temp") or 0) / 2) * 2 or None, "level": levels.get(n["id"]) or "",
                      "loaded": [str(d.get("title") or d.get("recipe") or "") for d in n.get("deployments") or [] if d.get("state") == "running"][:2],
                      "starting": any(d.get("state") == "starting" for d in n.get("deployments") or [])})
    serving = body.get("serving") if isinstance(body.get("serving"), dict) else {}
    speed = sum(float(s.get("decode_tps") or 0) for s in serving.values() if isinstance(s, dict))
    running = sum(int(s.get("running") or 0) for s in serving.values() if isinstance(s, dict))
    alerts = [{"name": a.get("name") or a.get("target") or "", "kind": a.get("kind") or "", "since": epoch(a.get("started"))}
              for a in (body.get("alerts") or {}).get("active") or [] if not a.get("expected")]
    return {"ok": True, "up": True, "nodes": nodes, "tps": round(speed / 5) * 5, "running": running, "alerts": alerts[:3],
            "jobs": [str(j.get("title") or j.get("kind") or "") for j in body.get("jobs") or [] if isinstance(j, dict)][:3]}


# -- a computer or a camera, through Baird -----------------------------------------------------------------------------------
def camera(hub: Any, params: dict[str, str], now: float) -> dict[str, Any]:
    """Whether Baird is seeing something. Its device is never opened from here: only the person does that."""
    up, body = _ask(hub, "baird", "/api/status")
    capture = (body or {}).get("capture") if up else {}
    capture = capture if isinstance(capture, dict) else {}
    source = (body or {}).get("source") if up else {}
    name = (source or {}).get("name") or (source or {}).get("label") or capture.get("device") or ""
    return {"ok": True, "up": up, "live": capture.get("state") == "running", "state": str(capture.get("state") or ""), "name": str(name)[:60]}


def picture(hub: Any) -> Optional[bytes]:
    """What Baird sees now as a JPEG, or None. Only from a capture that is already running."""
    app = hub.get("baird")
    if app is None or not camera(hub, {}, 0)["live"]:
        return None
    res = call_app(hub.reachable(app), "screen_look", {"save": False, "max_side": 1600}, timeout=15.0, caller="hub")
    return _jpeg(res)


def _jpeg(value: Any) -> Optional[bytes]:
    """The first picture inside a tool's answer, whatever it calls it."""
    if isinstance(value, dict):
        for key in ("data", "base64", "_image", "image", "data_base64"):
            text = value.get(key)
            if isinstance(text, str) and len(text) > 200:
                try:
                    raw = base64.b64decode(text.split(",", 1)[1] if text.startswith("data:") else text, validate=True)
                except (binascii.Error, ValueError):
                    continue
                if raw[:2] == b"\xff\xd8":
                    return raw
        value = list(value.values())
    if isinstance(value, list):
        return next((found for item in value if (found := _jpeg(item))), None)
    return None


# -- one thing ---------------------------------------------------------------------------------------------------------------
def thing(hub: Any, params: dict[str, str], now: float) -> dict[str, Any]:
    """One thing of an app, big: its picture, its page or its table."""
    uri = params.get("uri") or ""
    materials = hub.facet("materials")
    row = materials.look(uri) if materials is not None else None
    if row is None:
        return {"ok": True, "found": False, "title": "", "blocks": []}
    shown = materials.preview(uri)
    return {"ok": True, "found": True, "title": row["title"], "type": row["type"], "app": row["app"], "blocks": (shown.get("blocks") or [])[:6] if isinstance(shown, dict) else []}


VIEWS = {"dia": day, "mesa": desk, "faustus": faustus, "sparks": sparks, "camara": camera, "cosa": thing}


def feed(hub: Any, view: str, params: dict[str, str], now: float) -> dict[str, Any]:
    ask = VIEWS.get(view)
    if ask is None:
        return {"ok": False, "status": 404, "error": f"unknown view: {view}"}
    return ask(hub, params, now)

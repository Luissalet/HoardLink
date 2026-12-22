"""The way back from what was opened to where it was opened (facet ``arrivals``).

A person opens a document from a search, a source from a chapter, a figure from a slide: each lives in another app, in
another window. ``POST /api/open`` keeps where they were (``origin``, sent by the page that opens) and the page that
receives them asks whether it is an arrival, shows «Volver a la búsqueda «alquiler»» and goes back with one key::

    POST /api/open     {uri, locator?, title?, origin: {page, title?, uri?, row?, scroll?, view?}}
    GET  /api/arrival?app=kafka&page=/%23/documentos/41
         {"ok": true, "found": true, "exact": true, "id", "uri", "title", "ts",
          "origin": {"app", "app_name", "page", "title", "uri", "view"},
          "returned": {"id", "row", "scroll", "ts"}}          only on the page somebody has just come back to
    POST /api/arrival/back {id? | uri? | app?, mode?: "page"}
         {"ok": true, "opened": true, "url", "origin"}        ``opened: false``: the page follows ``url`` itself

``page`` is a path of the app that sent it (path, query and fragment), never an address elsewhere, and the app is the
one that asks with its token. ``exact`` says the page asked about is the item's own address; an app that rewrites its
address as it loads is still recognised for :data:`JUST_OPENED_S`. ``row`` and ``scroll`` put the selection and the
scroll back when the page had to be loaded again. An origin that never sent its page (an app that opens through its own
server) still gives its window. Tool: ``hub_return_point`` (``go: true`` goes there).
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
import uuid
from typing import Any, Optional
from urllib.parse import unquote, urlsplit

from . import desktop, ui_session
from ..atomic import replace_with_retry
from .facets import Facet, Request, deny_anonymous
from .open_uri import URI_RE, deliver_open, join, open_route_of

logger = logging.getLogger("hoard_hub.arrivals")

ROUTE = "/api/arrival"
FILE_NAME = "arrivals.json"
#: How long an opened item still counts as an arrival, and how long any page of its app does right after opening.
KEEP_S = 12 * 3600.0
JUST_OPENED_S = 120.0
#: How long the page somebody went back to may take to ask what to put back (it may have to load first).
RETURNED_S = 90.0
KEEP = 60
PAGE_MAX = 4096
HUB = "hub"
_APP = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")

open_window = desktop.open_window                             # stand-ins for tests


def page_of(address: Any) -> str:
    """The part of an address that names the page (path, query and fragment), decoded and without a final ``/``."""
    parts = urlsplit(str(address or "").strip()[:PAGE_MAX])
    page = parts.path or "/"
    page += f"?{parts.query}" if parts.query else ""
    page += f"#{parts.fragment}" if parts.fragment else ""
    return unquote(page).rstrip("/") or "/"


def _line(value: Any, limit: int) -> str:
    text = " ".join(str(value or "").split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _page(value: Any) -> Optional[str]:
    page = str(value or "").strip()
    if not page.startswith("/") or page.startswith("//") or "\\" in page or len(page) > PAGE_MAX or re.search(r"[\s\x00-\x1f]", page):
        return None
    return page


def clean_origin(raw: Any, caller: Any) -> Optional[dict[str, Any]]:
    """Where an item was opened from, as its page sends it; None when nobody can be sent back. ``caller`` is who asks:
    an app's id, or the Hub's own page. ``{view, hash, label}`` is how the Hub's older pages say it."""
    app = str(caller or "").strip().lower()
    app = HUB if app in ("", "ui", HUB) else app
    if not _APP.fullmatch(app):
        return None
    if not isinstance(raw, dict):
        return {"app": app, "page": None} if app != HUB else None
    page = _page(raw.get("page"))
    if page is None and app == HUB and str(raw.get("hash") or "").startswith("#"):
        page = _page("/" + str(raw["hash"]))
    if page is None and app == HUB:
        return None
    out: dict[str, Any] = {"app": app, "page": page}
    title, view = _line(raw.get("title") or raw.get("label"), 120), str(raw.get("view") or "").strip()
    if title:
        out["title"] = title
    if re.fullmatch(r"[a-z]{1,20}", view):
        out["view"] = view
    for key in ("uri", "row"):
        value = str(raw.get(key) or "").strip()
        if value and len(value) <= 2048 and URI_RE.match(value):
            out[key] = value
    scroll = [[str(s[0])[:400], int(s[1])] for s in raw.get("scroll") or [] if isinstance(s, (list, tuple)) and len(s) == 2
              and isinstance(s[1], (int, float))][:8] if isinstance(raw.get("scroll"), list) else []
    if scroll:
        out["scroll"] = scroll
    return out


class ArrivalsFacet(Facet):
    id = "arrivals"

    def __init__(self, hub: Any):
        super().__init__(hub)
        self.clock = time.time
        self.path = os.path.join(str(hub.config.data_dir), FILE_NAME)
        self._lock = threading.Lock()
        self._returned: dict[str, dict[str, Any]] = {}
        self._rows = self._read()

    def _read(self) -> list[dict[str, Any]]:
        try:
            with open(self.path, encoding="utf-8") as fh:
                rows = json.load(fh)
        except (OSError, ValueError):
            return []
        return [r for r in rows if isinstance(r, dict) and r.get("id") and isinstance(r.get("origin"), dict)][:KEEP] if isinstance(rows, list) else []

    def _save(self) -> None:
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            with open(self.path + ".tmp", "w", encoding="utf-8") as fh:
                json.dump(self._rows, fh, ensure_ascii=False)
            replace_with_retry(self.path + ".tmp", self.path)
        except OSError:
            logger.warning("%s could not be written", self.path, exc_info=True)

    # -- noting --------------------------------------------------------------------------------------------------------
    def record(self, opened: dict[str, Any], origin: Any, caller: Any, title: Any = None) -> Optional[str]:
        """Note an item that has just been opened (the answer of ``open_uri``) and where from. Its id, or None."""
        clean = clean_origin(origin, caller)
        if clean is None:
            return None
        base = str(getattr(self.hub.config, "url", "") or "").rstrip("/")
        url = str(opened.get("opened_url") or opened.get("url") or "")
        owners = {str(opened.get(k) or "").casefold() for k in ("opened_app", "app", "uri_app", "hosted_in")} - {""}
        if base and url.startswith(base + "/"):
            owners.add(HUB)
        row = {"id": uuid.uuid4().hex[:16], "uri": str(opened.get("uri") or ""), "title": _line(title, 160), "apps": sorted(owners),
               "page": page_of(url), "ts": self.clock(), "origin": clean}
        with self._lock:
            self._rows = [row, *(r for r in self._rows if (r["uri"], r["origin"]["app"]) != (row["uri"], clean["app"]))][:KEEP]
            self._save()
        return row["id"]

    # -- asking --------------------------------------------------------------------------------------------------------
    def _names(self) -> dict[str, str]:
        opener = self.hub.facet("open_uri")
        return {str(a.get("id")): str(a.get("name") or a.get("id")) for a in (opener._apps() if opener else [])}

    def _public(self, row: dict[str, Any], **more: Any) -> dict[str, Any]:
        origin = {k: v for k, v in row["origin"].items() if k not in ("row", "scroll")}
        origin["app_name"] = "Hoard Hub" if origin["app"] == HUB else self._names().get(origin["app"], origin["app"])
        if origin["app"] == HUB:                               # how the Hub's own pages have always said it
            origin.update(hash=str(origin.get("page") or "/")[1:], label=origin.get("title", ""), view=origin.get("view", "page"))
        return {"ok": True, "found": True, "id": row["id"], "uri": row["uri"], "title": row["title"], "ts": row["ts"], "origin": origin, **more}

    def find(self, apps: Any, page: Any = None) -> dict[str, Any]:
        """The arrival the ``page`` of one of ``apps`` belongs to, newest first; ``found: false`` when it is none."""
        who = {str(a).strip().casefold() for a in ([apps] if isinstance(apps, str) else apps or []) if a}
        now, wanted, recent, hit = self.clock(), page_of(page), None, None
        with self._lock:
            rows = [r for r in self._rows if now - r["ts"] < KEEP_S and who & set(r["apps"])]
            came = [r for a, r in self._returned.items() if a in who and now - r["ts"] < RETURNED_S]
        for row in rows:
            if page and row["page"] == wanted:
                hit = self._public(row, exact=True)
                break
            if recent is None and now - row["ts"] < JUST_OPENED_S:
                recent = row
        out = hit or (self._public(recent, exact=False) if recent else {"ok": True, "found": False})
        for r in came:
            if r["page"] is None or r["page"] == wanted:
                out["returned"] = {k: r.get(k) for k in ("id", "row", "scroll", "ts")}
        return out

    def _pick(self, key: Any = None, uri: Any = None, app: Any = None) -> Optional[dict[str, Any]]:
        want = str(uri or "").strip().partition("#")[0]
        now = self.clock()
        with self._lock:
            for row in self._rows:
                if key and row["id"] != key or want and row["uri"].partition("#")[0] != want or app and str(app).casefold() not in row["apps"]:
                    continue
                if key or now - row["ts"] < KEEP_S:
                    return dict(row)
        return None

    def point(self, uri: Any = None, app: Any = None) -> dict[str, Any]:
        """The way back of ``uri``, of the last item opened in ``app``, or of the last one opened anywhere."""
        row = self._pick(uri=uri, app=app)
        return self._public(row, url=self._where(row["origin"])[1]) if row else {"ok": True, "found": False}

    # -- going back ----------------------------------------------------------------------------------------------------
    def _where(self, origin: dict[str, Any]) -> tuple[dict[str, Any], str]:
        """``(app entry, address)`` of an origin; the entry is empty when the app is no longer known."""
        page = origin.get("page") or "/"
        if origin["app"] == HUB:
            base = str(getattr(self.hub.config, "url", "") or "").rstrip("/")
            return {"id": HUB, "name": "Hoard Hub", "state": "running"}, base + page
        opener = self.hub.facet("open_uri")
        entry = next((a for a in (opener._apps() if opener else []) if str(a.get("id")).casefold() == origin["app"]), None)
        return (entry, join(str(entry.get("url") or ""), page)) if entry else ({}, "")

    def back(self, key: Any = None, uri: Any = None, app: Any = None, *, page: bool = False) -> dict[str, Any]:
        """Bring the window an item was opened from to the front, on the page it was, and tell that page what to put
        back. ``opened: false`` with ``url`` when there is no window to bring: an isolated Hub, or ``page`` (a phone goes
        there in the tab it is in)."""
        row = self._pick(key, uri, app)
        if row is None:
            return {"ok": False, "status": 404, "code": "no_return_point", "error": "nothing to go back to"}
        origin = row["origin"]
        entry, url = self._where(origin)
        if not entry:
            return {"ok": False, "status": 404, "code": "unknown_app", "error": f"{origin['app']} is not one of the family's apps now"}
        out = {**{k: v for k, v in self._public(row).items() if k in ("ok", "id", "uri", "origin")}, "url": url}
        if entry.get("state") in ("down", "stopped") and origin["app"] != "faustus":
            started = self.hub.start(origin["app"], wait=True)
            if not started.get("ok"):
                return {**out, "ok": False, "status": int(started.get("status") or 409), "code": "start_failed",
                        "error": str(started.get("error") or "the app did not start")}
        with self._lock:
            self._returned[origin["app"]] = {"id": uuid.uuid4().hex[:12], "page": page_of(origin["page"]) if origin.get("page") else None,
                                             "row": origin.get("row"), "scroll": origin.get("scroll"), "ts": self.clock()}
        cfg = self.hub.config
        if page or getattr(cfg, "isolated", False):
            return {**out, "opened": False, "mode": "page" if page else "headless"}
        size = getattr(cfg, "window_size", (1280, 860))
        look = {"browser": cfg.browser, "size": (int(size[0]), int(size[1])), "engine": cfg.window_engine,
                "home": str(entry.get("url") or getattr(cfg, "url", "") or "")}
        if origin["app"] == HUB:
            shown = open_window(url, desktop.HUB_WINDOW_ID, cfg.profiles_dir, name="Hoard Hub",
                                icon=os.path.join(os.path.dirname(desktop.SHELL_DIR), "app-icon.png"),
                                browser_url=lambda: ui_session.launch_url(url, cfg.data_dir), **look)
        else:
            app_ = self.hub.get(origin["app"])
            route = open_route_of(app_.family) if app_ else None
            if route:                                          # an app with a window of its own never moved: bring it forward
                payload = {"uri": origin["uri"].partition("#")[0], "locator": None} if origin.get("uri") else {}
                shown = deliver_open(app_, route, payload, str(entry.get("state") or "running"))
            else:
                shown = open_window(url, origin["app"], cfg.profiles_dir, name=str(entry.get("name") or origin["app"]),
                                    icon=getattr(app_, "icon_path", None), **look)
        out.update(opened=bool(shown.get("ok")), mode=shown.get("mode"))
        if not shown.get("ok"):
            out.update(ok=False, status=502, code="open_failed", error=str(shown.get("error") or "not opened"))
        return out

    # -- routes --------------------------------------------------------------------------------------------------------
    def get(self, req: Request) -> Optional[Any]:
        if req.path != ROUTE:
            return None
        caller = req.caller()
        return deny_anonymous(req) or self.find([req.q("app"), HUB if caller in ("ui", HUB) and not req.q("app") else caller], req.q("page"))

    def post(self, req: Request) -> Optional[Any]:
        if req.path != ROUTE + "/back":
            return None
        body = req.body or {}
        return deny_anonymous(req) or self.back(body.get("id"), body.get("uri"), body.get("app"), page=body.get("mode") == "page")


__all__ = ["ArrivalsFacet", "clean_origin", "page_of"]

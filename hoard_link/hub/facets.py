"""Facets: self-contained parts of the hub that bring their own routes, tools and UI.

The hub's core (apps, events, rules, jobs, backups, leases, repos) is wired by
hand in ``core.py`` / ``server.py`` / ``tools.py``. Everything added in 0.7 —
notifications, spheres, the mail gateway, chat sources, Today and the family
calendar, references between apps, the global search and the jobs view — is a
*facet*: one module with one class that

* is built once with the :class:`~hoard_link.hub.core.Hub` (``Facet(hub)``),
  may start background threads in :meth:`Facet.start` and stops them in
  :meth:`Facet.close`;
* answers its own HTTP routes through :meth:`Facet.get` / :meth:`Facet.post`
  (return ``None`` when the path is not yours);
* lists its agent tools in :meth:`Facet.tools` (same shape as
  ``tools.catalogue()``) and runs them in :meth:`Facet.handlers`;
* names the UI scripts it ships in ``hoard_link/hub/ui/`` (``ui_scripts``);
  ``/api/facets`` tells the page which ones to load.

A facet that fails to build is logged and skipped: the rest of the hub runs.

A route handler gets a :class:`Request` (path, query, body, ``caller()``)
and returns a :class:`Reply` or a plain ``dict`` (sent as JSON, status 200
unless the dict says ``ok: False`` and carries ``status``).
"""

from __future__ import annotations

import importlib
import logging
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

logger = logging.getLogger("hoard_hub.facets")

#: Facet modules, in load order (later facets may use earlier ones through ``hub.facet(id)``).
FACET_MODULES = (
    "notify",
    "spheres",
    "refs",
    "mailgate",
    "chats",
    "fleet",
    "today",
    "agenda",
    "summaries",
    "modes",
    "screens",
    "search",
    "saved_searches",
    "proposals",
    "taste",
    "open_uri",
    "arrivals",
    "handoffs",
    "flows",
    "miniapps",
    "materials",
    "compare",
    "can",
    "desk",
    "world",
    "find",
    "embeds",
    "orders",
    "blender",
    "worktrack",
    "purchases",
    "web",
    "services",
    "workspace",
    "resources",
    "capture",
    "tray",
    "talk",
    "browser_extension",
    "capabilities",
    "toolbox",
    "production",
    "hub_app_calls",
    "station_drafts",
    "eyes",
    "piece_checks",
    "skills",
    "mcp_relay",
    "instances",
    "local_programs",
    "compiled_ui",
    # Must precede AgoraFacet, whose historical /api/agora prefix catches all
    # console routes that it does not recognize.
    "agora_console",
    "agora",
    "agora_foreman",
    "order_receipts",
    "integration",
    "coordination",
    "agent_sessions",
    "changes",
    "executors",
    "app_source",
    "aliases",
    "knowledge",
    "knowledge_status",
    "parity",
    "brainbus",
    "app_host",
    "keepalive",
    "disks",
    "stalled_calls",
    "workshop",
    "app_restore",
    "yesterday",
    "link_check",
    "today_home",
    "live_map",
    "night",
    "prose",
    "faults",
    "yearbook",
    "listen",
    "manifest_watch",
    "trace_graph",
    "shortcuts",
    "travel",
    "waiting",
    "model_queue",
    "coming_back",
    "outside",
    "margin",
    "language",
)

#: ``(agent, session)`` of the tool call being answered, for a facet that treats what an agent did itself differently.
calling: ContextVar[tuple[str, str]] = ContextVar("hoard_hub_calling", default=("", ""))

# These facets can create processes independently of the app fixture launcher.
_PROCESS_FACETS = frozenset({
    "app_host", "workshop",
    "agent_sessions", "agora_console", "changes", "compiled_ui", "executors", "eyes", "integration",
    "local_programs", "mailgate", "mcp_relay", "parity", "piece_checks", "screens", "web", "yesterday",
})


#: They watch the PC, its agents and its programs: on a trip (travel_state.py) they answer what they know and do nothing
#: on their own.
_HOME_FACETS = frozenset({"agora_console", "agora_foreman", "disks", "fleet", "integration"})


@dataclass
class Reply:
    """A non-default answer: another status, or raw bytes (an .ics file)."""

    payload: Any = None
    status: int = 200
    body: Optional[bytes] = None
    content_type: str = "application/json; charset=utf-8"
    headers: dict[str, str] = field(default_factory=dict)


@dataclass
class Request:
    method: str
    path: str
    query: dict[str, list[str]]
    body: dict[str, Any]
    caller: Callable[[], Optional[str]]       # family caller: app id, "hub", "ui" or None
    agent: Callable[[], bool]                 # True when the hub's own bearer token was sent
    headers: Any = None

    def q(self, key: str, default: Any = None) -> Any:
        v = self.query.get(key)
        return v[0] if v else default

    def q_int(self, key: str, default: int = 0) -> int:
        try:
            return int(self.q(key, default))
        except (TypeError, ValueError):
            return default

    def q_bool(self, key: str, default: bool = False) -> bool:
        v = self.q(key)
        if v is None:
            return default
        return str(v).strip().lower() in ("1", "true", "yes", "on")


ANONYMOUS_ERROR = "a family bearer token (or the hub's own page) is required"
HUB_ONLY_ERROR = "only the hub's own page or the hub token may do this"


def deny_anonymous(req: Request) -> Optional[dict[str, Any]]:
    """The answer for a data route called by nobody the Hub knows (no session of the Hub's page, no family token);
    None when the caller is known. Every route that returns family data starts with it."""
    if req.caller() is None:
        return {"ok": False, "status": 401, "error": ANONYMOUS_ERROR}
    return None


def deny_unless_hub(req: Request) -> Optional[dict[str, Any]]:
    """Like :func:`deny_anonymous`, and an app's own token is not enough either (actions of the Hub itself)."""
    who = req.caller()
    if who is None:
        return {"ok": False, "status": 401, "error": ANONYMOUS_ERROR}
    if who not in ("ui", "hub"):
        return {"ok": False, "status": 403, "error": HUB_ONLY_ERROR}
    return None


#: Page scripts written for another look of the Hub. They stay in the package and their routes answer, but the pages do not load them.
SET_ASIDE = frozenset({"app_host.js", "can.js", "changes.js", "faults.js", "find.js", "model_queue.js", "modes.js", "prose.js", "screens.js",
                       "shortcuts.js", "summaries.js", "taste.js", "words.js", "yearbook_entry.js", "yesterday_apps.js"})


class Facet:
    """Base class. Override what you need."""

    id = "facet"
    ui_scripts: tuple[str, ...] = ()
    ui_deferred_tab: tuple[str, str, str, int] | None = None
    #: A program that is not an app of the family but takes its materials: ``{id, name, materials}`` (the block an app puts
    #: in its manifest). Its tools are the ones of the facet; :meth:`guest_status` says whether it can take something now.
    #: With ``lists: True`` it also has things of its own: :meth:`guest_ask` and :meth:`guest_fetch` answer the routes of an app.
    guest: dict[str, Any] | None = None

    def __init__(self, hub: Any):
        self.hub = hub

    def start(self) -> None:
        pass

    def close(self) -> None:
        pass

    def get(self, req: Request) -> Optional[Any]:
        return None

    def post(self, req: Request) -> Optional[Any]:
        return None

    @classmethod
    def tools(cls) -> list[dict[str, Any]]:
        return []

    def handlers(self) -> dict[str, Callable[[dict[str, Any]], Any]]:
        return {}

    def guest_status(self) -> dict[str, Any]:
        """``{running, can_start, reason}`` of the program, as :meth:`materials.MaterialsFacet.status` says it of an app."""
        return {"running": False, "can_start": False, "reason": "not_installed"}

    def guest_ask(self, path: str, timeout: float = 8.0) -> tuple[Optional[int], Any]:
        """``(status, JSON)`` of ``GET path`` (``/api/family/things…``), for a guest that lists."""
        return None, {"error": "it has no list"}

    def guest_fetch(self, src: str, headers: Optional[dict[str, str]] = None, timeout: float = 60.0) -> tuple[Optional[int], dict[str, str], bytes]:
        """``(status, headers, bytes)`` of a file of its things."""
        return None, {}, b""

    def info(self) -> dict[str, Any]:
        data: dict[str, Any] = {"id": self.id, "ui_scripts": [name for name in self.ui_scripts if name not in SET_ASIDE]}
        if self.ui_deferred_tab:
            tab_id, spanish, english, order = self.ui_deferred_tab
            data["deferred_tab"] = {"id": tab_id, "label": {"es": spanish, "en": english}, "order": order}
        return data


def _facet_class(module: Any) -> Optional[type]:
    for value in vars(module).values():
        if isinstance(value, type) and issubclass(value, Facet) and value is not Facet and value.__module__ == module.__name__:
            return value
    return None


def load_all(hub: Any, modules: tuple[str, ...] = FACET_MODULES) -> list[Facet]:
    out: list[Facet] = []
    hub._facets_by_id = {}
    for name in modules:
        if getattr(getattr(hub, "config", None), "isolated", False) and name in _PROCESS_FACETS:
            continue
        try:
            mod = importlib.import_module(f"{__package__}.{name}")
        except ModuleNotFoundError as exc:
            if exc.name and exc.name.endswith(f".{name}"):
                continue              # not shipped in this build
            logger.exception("facet %s failed to import", name)
            continue
        except Exception:  # noqa: BLE001
            logger.exception("facet %s failed to import", name)
            continue
        cls = _facet_class(mod)
        if cls is None:
            continue
        try:
            facet = cls(hub)
        except Exception:  # noqa: BLE001
            logger.exception("facet %s failed to build", name)
            continue
        out.append(facet)
        hub._facets_by_id[facet.id] = facet
    return out


def start_all(facets: list[Facet]) -> None:
    from .travel_state import node_home

    travelling = node_home() is not None
    for f in facets:
        if travelling and f.id in _HOME_FACETS:
            continue
        try:
            f.start()
        except Exception:  # noqa: BLE001
            logger.exception("facet %s failed to start", f.id)


def close_all(facets: list[Facet]) -> None:
    for f in reversed(facets):
        try:
            f.close()
        except Exception:  # noqa: BLE001
            logger.exception("facet %s failed to close", f.id)


def dispatch(facets: list[Facet], req: Request) -> Optional[Any]:
    if req.method == "GET" and req.path == "/api/facets":
        return {"ok": True, "facets": [f.info() for f in facets]}
    for f in facets:
        fn = f.get if req.method == "GET" else f.post
        res = fn(req)
        if res is not None:
            return res
    return None


def catalogue() -> list[dict[str, Any]]:
    """Every facet's tools, without a hub (the MCP bridge lists tools before it has one)."""
    out: list[dict[str, Any]] = []
    for name in FACET_MODULES:
        try:
            mod = importlib.import_module(f"{__package__}.{name}")
        except Exception:  # noqa: BLE001
            continue
        cls = _facet_class(mod)
        if cls is not None:
            try:
                out.extend(cls.tools())
            except Exception:  # noqa: BLE001
                logger.exception("facet %s tools() failed", name)
    return out


def handlers(facets: list[Facet]) -> dict[str, Callable[[dict[str, Any]], Any]]:
    out: dict[str, Callable[[dict[str, Any]], Any]] = {}
    for f in facets:
        try:
            out.update(f.handlers())
        except Exception:  # noqa: BLE001
            logger.exception("facet %s handlers() failed", f.id)
    return out

"""Open by URI: turn a family URI (``hoard://<app>/<type>/<id>``) and an optional passage locator into the address of
that thing inside the app that owns it.

The contract is opt-in. An app declares, in its manifest (``faustus-plugin.json``), how its URIs map to its own pages::

    "x-family": {"open": [
        {"uri": "hoard://kafka/document/{id}", "path": "/documents/{id}"},
        {"uri": "hoard://links/document/article-{id}", "path": "/#/read/{id}?at={locator}"},
        {"uri": "hoard://talos/{kind}/{rest*}", "path": "/memory?uri={uri}"}
    ]}

* ``uri`` is a pattern over the URI without its ``#fragment``. Literal text must match exactly. ``{name}`` matches one
  path segment (no ``/``), ``{name*}`` matches the rest of the URI (one or more segments). Names are
  ``[a-z_][a-z0-9_]*``. ``uri`` and ``locator`` are reserved names.
* ``path`` is where that item lives, relative to the app's address. It starts with ``/``, ``#`` or ``?``. Placeholders
  are filled with the decoded value, percent-encoded again (``{name*}`` keeps its ``/``). ``{uri}`` is the whole URI and
  ``{locator}`` the passage locator, both encoded. A pattern whose path uses ``{locator}`` is only used when a locator
  is given; list it before the same pattern without the locator.
* ``locator`` (optional) is a pattern over the passage locator, such as ``page:{page}``: the entry is used only when
  the locator matches it, and its placeholders can be used in ``path`` (``"path": "/#/doc/{id}?p={page}"``).
* The first pattern that matches wins. Invalid patterns are ignored and reported (:func:`declared_patterns`).

An app hosted inside another (``x-family.absorbed_by: {id, module}``, not standalone) resolves under its host: its own
patterns are relative to ``/<module>`` on the host's address, the host may also declare patterns for the guest's URIs
(relative to the host's root), and without any pattern the guest's module page on the host opens.

:func:`resolve` is pure: it takes the URI, the locator and the apps as plain dicts (``id, name, url, state, launchable,
family``) and returns where to go, whether it is the exact place (``exact``), and what the Hub must do first
(``action``: ``open``, ``start`` when the app is stopped and can be started, ``unavailable`` otherwise).
:class:`OpenUriFacet` serves it: ``GET /api/open?uri=&locator=``, ``POST /api/open`` (opens it in the app's usual
window, starting the app first when ``start`` is true), ``GET /api/open/recall?q=`` (the central memory's hits, each
already resolved), ``GET /api/open/describe?uri=`` (the item's title and app, for a link's label) and the read-only
tools ``hub_open_uri`` and ``hub_describe_uri``.

**The fallback destination.** When no pattern gives the exact place (``exact: false``) and the central memory is
running, the answer also carries ``memory_page: {url, app, app_name, state}``: the memory's own page for that item
(``<memory>/item?uri=…&locator=…``, the path the memory declares in ``x-family.item_page.path``). With a registered
owner it is an alternative destination. For a known item without an owner it is the default destination.

**Family links on the Hub's own pages.** The facet also serves the browser script of «family links»
(``GET /api/family/uri-links.js``) and answers the routes that script calls under the names every app uses
(``/api/family/open``, ``/api/family/open/describe``), so the same ``hoardLinks.enhance(root)`` works here.
"""

from __future__ import annotations

import json
import re
import threading
import time
from dataclasses import replace
from typing import Any, Callable, Iterable, Optional
from urllib.parse import quote, unquote, urlsplit

from . import contract, desktop
from .travel_state import FROM_DOOR
from .facets import Facet, Reply, Request, deny_anonymous

URI_RE = re.compile(r"^hoard://([a-z0-9][a-z0-9_-]{0,63})/([^#\s]+)(?:#(.*))?$")
_PLACEHOLDER = re.compile(r"\{([a-z_][a-z0-9_]*)(\*?)\}")
_RESERVED = {"uri", "locator"}
MAX_PATTERNS = 64
MAX_URI = 2048
MAX_LOCATOR = 512
MEMORY_APP = "mopple"
MEMORY_TOOL = "mopple_recall"
MEMORY_TIMEOUT_S = 4.0
DATE_KEYS = ("valid_from", "recorded_from", "recorded_at", "updated_at", "created_at", "date")
#: Where the central memory shows any item it holds, unless its manifest says otherwise (``x-family.item_page.path``).
ITEM_PAGE_PATH = "/item?uri={uri}&locator={locator}"
#: The reasons an answer is not the exact place and the memory's page is worth offering.
FALLBACK_REASONS = ("no_pattern", "no_match", "module_off")
#: ``describe``: the memory's card tool, its deadline and how long an answer is kept (a miss or a failure, less).
CARD_TOOL = "mopple_get"
DESCRIBE_TIMEOUT_S = 1.2
DESCRIBE_CACHE_S = 300.0
DESCRIBE_FAIL_CACHE_S = 15.0
DESCRIBE_CACHE_SIZE = 512
DESCRIBE_MAX_INFLIGHT = 8
MAX_TITLE = 200
#: What the recall of the palette asks besides the hits (an older memory that refuses them is asked again without).
RECALL_EXTRAS = {"dates": True, "matched_terms": True, "facets": ["origin_app"]}
SCRIPT_PATH = "/api/family/uri-links.js"
#: The Hub's own routes and the names every app serves them under (what the «family links» script calls by default).
OPEN_PATHS = ("/api/open", "/api/family/open")
DESCRIBE_PATHS = ("/api/open/describe", "/api/family/open/describe")

#: Stand-in for tests: how a URL is shown in an app's own window (same call the Hub uses to open an app).
open_window: Callable[..., dict[str, Any]] = desktop.open_window
open_in_browser: Callable[[str], dict[str, Any]] = desktop.open_in_browser

RUNNING = ("running", "foreign")


def open_route_of(family: Any) -> Optional[str]:
    """Return a plain, app-relative bridge route declared in the manifest."""
    route = family.get("open_route") if isinstance(family, dict) else None
    if (isinstance(route, str) and re.fullmatch(r"/[A-Za-z0-9._~/-]{0,199}", route)
            and "//" not in route and ".." not in route.split("/")):
        return route
    return None


def deliver_open(app: Any, route: str, payload: dict[str, Any], state: str) -> dict[str, Any]:
    """Ask the app to show the item, or bring its window forward for an empty payload."""
    if state in ("foreign", "down"):
        return {"ok": False, "mode": "app", "error": "the app's bridge is unavailable"}
    status, body = contract.app_request(app, "POST", route, payload, timeout=5.0)
    reply = body if isinstance(body, dict) else {}
    if (status == 200 and reply.get("ok") is True and reply.get("opened") is True
            and isinstance(reply.get("exact"), bool)):
        return {"ok": True, "mode": "app", "exact": reply["exact"]}
    error = reply.get("code") or reply.get("error") or (f"HTTP {status}" if status else "no answer")
    return {"ok": False, "mode": "app", "error": str(error)[:200]}


#: Faustus is not one of the Hub's apps (it has no manifest of its own), yet it owns ``hoard://faustus/...`` addresses.
#: Its pages, as Studio serves them (``src/family_memory.py``): a conversation, a brain note and a saved family example open exactly;
#: any other kind (a memory, an indexed document, a concept) opens Studio's home, with the central memory's page. A mini
#: app opens in a window of its own (``miniapps``).
FAUSTUS_APP = "faustus"
FAUSTUS_OPEN = (
    {"uri": "hoard://faustus/chat/{id}", "path": "/studio?s={id}"},
    {"uri": "hoard://faustus/note/{id}", "path": "/api/brain/family-note/{id}?locator={locator}"},
    {"uri": "hoard://faustus/note/{id}", "path": "/api/brain/family-note/{id}"},
    {"uri": "hoard://faustus/example/{id}", "path": "/library?type=family&example={id}"},
    {"uri": "hoard://faustus/miniapp/{id}", "path": "/apps/{id}"},
)


def faustus_entry(status: Any) -> Optional[dict[str, Any]]:
    """Faustus as an app entry for :func:`resolve` (``id, name, url, state, launchable, family``), from the Hub's
    Faustus status (local, or on a Spark: ``remote_url`` / ``remote_state``); None when nothing says where it is."""
    if not isinstance(status, dict):
        return None
    remote = bool(status.get("where")) and bool(status.get("remote_url"))
    url = str(status.get("remote_url") if remote else status.get("url") or "").rstrip("/")
    if not url:
        return None
    if remote:
        state = str(status.get("remote_state") or "down")
    else:
        state = "running" if status.get("reachable") else "down"
    return {"id": FAUSTUS_APP, "name": "Faustus", "url": url, "state": state, "launchable": False,
            "family": {"open": [dict(p) for p in FAUSTUS_OPEN]}}


#: Spaces that own ``hoard://<space>/...`` addresses without being an app of their own. They live in the Hub:
#: «agora» is the Hub's Ágora (a thread and the decision taken in it open at ``#agora-<id>``); «agents» is the agents'
#: own knowledge (their memory and protocols, imported by the central memory), which has no page anywhere but the
#: memory's. What a space cannot open exactly (an agents' note, a production decision) opens the memory's page of the
#: item (``prefer_memory_page``: the item itself), and the Ágora when the memory is not running.
HUB_SPACES: dict[str, dict[str, Any]] = {
    "agora": {"name": "Ágora", "home": "/#hub/agora", "prefer_memory_page": True, "open": (
        {"uri": "hoard://agora/decision/thread-{id}", "path": "/#agora-{id}"},
        {"uri": "hoard://agora/thread/{id}", "path": "/#agora-{id}"},
        {"uri": "hoard://agora/thread-{id}", "path": "/#agora-{id}"},
    )},
    "agents": {"name": "Agentes", "home": "/#hub/agora", "open": (), "prefer_memory_page": True},
}


#: A thread or a task of the Ágora, in any of the spellings its addresses have had.
AGORA_ITEM = re.compile(r"^hoard://agora/(?:decision/)?(thread|task)[/-](\d+)$", re.IGNORECASE)


def missing_item(uri: str) -> dict[str, Any]:
    """The answer for an address whose owner is known and whose item is not: nothing opens in its place."""
    return {"ok": False, "status": 404, "code": "not_found", "uri": uri, "uri_app": uri.split("/", 3)[2].lower(),
            "error": "nothing has that address any more",
            "note": _note("No existe nada con esa dirección.", "Nothing has that address.")}


def space_entries(hub_url: Any, present: Iterable[str] = ()) -> list[dict[str, Any]]:
    """The Hub's own spaces (:data:`HUB_SPACES`) as app entries for :func:`resolve`, served by the Hub at ``hub_url``
    (always running: it is answering). A space that a real app already claims is left out."""
    url = str(hub_url or "").rstrip("/")
    if not url:
        return []
    taken = {str(p).casefold() for p in present}
    out = []
    for space_id, spec in HUB_SPACES.items():
        if space_id in taken:
            continue
        out.append({"id": space_id, "name": spec["name"], "url": url, "state": "running", "launchable": False,
                    "home": spec["home"], "hub_space": True,
                    **({"prefer_memory_page": True} if spec.get("prefer_memory_page") else {}),
                    "family": {"open": [dict(p) for p in spec["open"]]}})
    return out


def _note(es: str, en: str) -> dict[str, str]:
    return {"es": es, "en": en}


def _has_parent_segment(path: str) -> bool:
    return ".." in unquote(urlsplit(path).path).replace("\\", "/").split("/")


# ---- patterns ---------------------------------------------------------------------------------------------------------

class Pattern:
    """One compiled ``{uri, path}`` entry of an app's ``x-family.open``."""

    __slots__ = ("uri", "path", "locator", "app", "regex", "names", "rest", "loc_regex", "loc_names", "needs_locator")

    def __init__(self, uri: str, path: str, locator: Optional[str] = None):
        m = URI_RE.match(uri)
        if not m or m.group(3) is not None:
            raise ValueError("uri must be hoard://<app>/<...> without a fragment")
        self.uri, self.path, self.app = uri, path, m.group(1)
        body = uri[len("hoard://"):]
        parts, names, rest, last = [], [], set(), 0
        for p in _PLACEHOLDER.finditer(body):
            name, star = p.group(1), p.group(2)
            if name in _RESERVED:
                raise ValueError(f"{{{name}}} is reserved and cannot appear in the uri")
            if name in names:
                raise ValueError(f"{{{name}}} appears twice")
            if star and p.end() != len(body):
                raise ValueError(f"{{{name}*}} must end the uri")
            parts.append(re.escape(body[last:p.start()]))
            parts.append(f"(?P<{name}>.+)" if star else f"(?P<{name}>[^/]+)")
            names.append(name)
            if star:
                rest.add(name)
            last = p.end()
        literal = body[last:]
        if "{" in _PLACEHOLDER.sub("", body) or "}" in _PLACEHOLDER.sub("", body):
            raise ValueError("unbalanced braces in the uri")
        parts.append(re.escape(literal))
        self.regex = re.compile("^" + "".join(parts) + "$")
        self.names, self.rest = tuple(names), frozenset(rest)
        self.locator, self.loc_regex, self.loc_names = locator, None, ()
        if locator is not None:
            self.loc_regex, self.loc_names = _locator_regex(locator, set(names))
        if not isinstance(path, str) or not path or path[0] not in "/#?":
            raise ValueError("path must start with /, # or ?")
        if (path.startswith("//") or "://" in path or "\\" in path or any(c.isspace() for c in path)
                or _has_parent_segment(path)):
            raise ValueError("path must stay inside the app (no host, no backslash, no spaces)")
        used = {p.group(1) for p in _PLACEHOLDER.finditer(path)}
        unknown = used - set(names) - set(self.loc_names) - _RESERVED
        if unknown:
            raise ValueError("path uses placeholders the uri does not define: " + ", ".join(sorted(unknown)))
        if any(p.group(2) for p in _PLACEHOLDER.finditer(path)):
            raise ValueError("write {name} in the path, without *")
        leftover = _PLACEHOLDER.sub("", path)
        if "{" in leftover or "}" in leftover:
            raise ValueError("unbalanced braces in the path")
        self.needs_locator = "locator" in used or locator is not None

    def match(self, uri_body: str, locator: str = "") -> Optional[dict[str, str]]:
        m = self.regex.match(uri_body)
        if not m:
            return None
        values = {}
        if self.loc_regex is not None:
            lm = self.loc_regex.match(locator or "")
            if not lm:
                return None
            values.update({name: lm.group(name) for name in self.loc_names})
        for name in self.names:
            raw = m.group(name)
            value = unquote(raw)
            if name in self.rest:
                if any(seg in ("", ".", "..") for seg in value.split("/")):
                    return None
            elif "/" in value or value in (".", ".."):
                return None
            values[name] = value
        return values

    def fill(self, values: dict[str, str], *, uri: str, locator: str) -> str:
        def sub(p: re.Match) -> str:
            name = p.group(1)
            if name == "uri":
                return quote(uri, safe="")
            if name == "locator":
                return quote(locator, safe="")
            return quote(values[name], safe="/" if name in self.rest else "")
        return _PLACEHOLDER.sub(sub, self.path)

    def to_dict(self) -> dict[str, str]:
        return {"uri": self.uri, **({"locator": self.locator} if self.locator is not None else {}), "path": self.path}


def _locator_regex(locator: Any, taken: set[str]) -> tuple[re.Pattern, tuple[str, ...]]:
    """A ``locator`` pattern (``page:{page}``): literal text and ``{name}`` parts, matched against the whole locator."""
    if not isinstance(locator, str) or not locator or len(locator) > 200:
        raise ValueError("locator must be a short pattern such as page:{page}")
    parts, names, last = [], [], 0
    for p in _PLACEHOLDER.finditer(locator):
        name = p.group(1)
        if p.group(2) or name in _RESERVED or name in taken or name in names:
            raise ValueError(f"locator placeholder {{{name}}} must be new, without *, and not uri or locator")
        parts += [re.escape(locator[last:p.start()]), f"(?P<{name}>.+?)"]
        names.append(name)
        last = p.end()
    leftover = _PLACEHOLDER.sub("", locator)
    if "{" in leftover or "}" in leftover:
        raise ValueError("unbalanced braces in the locator")
    parts.append(re.escape(locator[last:]))
    return re.compile("^" + "".join(parts) + "$"), tuple(names)


def declared_patterns(family: Any) -> tuple[list[Pattern], list[str]]:
    """The valid patterns of an app's ``x-family`` block, in order, and one message per invalid entry."""
    raw = family.get("open") if isinstance(family, dict) else None
    if raw is None:
        return [], []
    if not isinstance(raw, list):
        return [], ["x-family.open must be a list of {uri, path}"]
    out, errors = [], []
    for i, entry in enumerate(raw[:MAX_PATTERNS]):
        if not isinstance(entry, dict) or not isinstance(entry.get("uri"), str) or not isinstance(entry.get("path"), str):
            errors.append(f"open[{i}]: needs uri and path strings")
            continue
        try:
            out.append(Pattern(entry["uri"], entry["path"], entry.get("locator")))
        except ValueError as exc:
            errors.append(f"open[{i}]: {exc}")
    if len(raw) > MAX_PATTERNS:
        errors.append(f"open: only the first {MAX_PATTERNS} patterns are read")
    return out, errors


def parse_uri(uri: Any) -> tuple[str, str, str]:
    """``(app, body without the fragment, fragment)``; ``ValueError`` when it is not a family URI."""
    text = str(uri or "").strip()
    if len(text) > MAX_URI:
        raise ValueError("uri is too long")
    m = URI_RE.match(text)
    if not m:
        raise ValueError("uri must look like hoard://<app>/<type>/<id>")
    body = text[len("hoard://"):].split("#", 1)[0]
    return m.group(1), body, unquote(m.group(3) or "")


def join(base: str, path: str) -> str:
    """``path`` (``/x``, ``#/x`` or ``?x``) under ``base`` (an app's address, maybe with a path of its own)."""
    base = base.rstrip("/")
    return base + path if path.startswith("/") else base + "/" + path


_LOCATOR_PARAM = re.compile(r"([?&])[A-Za-z_][A-Za-z0-9_]*=\{locator\}(&?)")


def item_page_path(family: Any) -> str:
    """The path of the memory's item page: ``x-family.item_page.path`` of its manifest when it is usable (it starts
    with ``/``, stays inside the app and only uses ``{uri}`` and ``{locator}``), else :data:`ITEM_PAGE_PATH`."""
    declared = family.get("item_page") if isinstance(family, dict) else None
    path = declared.get("path") if isinstance(declared, dict) else None
    if (isinstance(path, str) and path.startswith("/") and not path.startswith("//") and "://" not in path
            and "\\" not in path and not any(c.isspace() for c in path) and not _has_parent_segment(path)
            and len(path) <= 300 and "{uri}" in path
            and {p.group(1) for p in _PLACEHOLDER.finditer(path)} <= _RESERVED
            and not any(p.group(2) for p in _PLACEHOLDER.finditer(path))
            and "{" not in _PLACEHOLDER.sub("", path) and "}" not in _PLACEHOLDER.sub("", path)):
        return path
    return ITEM_PAGE_PATH


def memory_page(uri: str, locator: str, apps: dict[str, dict[str, Any]]) -> Optional[dict[str, Any]]:
    """The central memory's page for ``uri`` (``{url, app, app_name, state}``), or None when the memory is not
    installed, not running or the URI is the memory's own. A query parameter that only carries ``{locator}`` is
    dropped when there is no locator."""
    memory = _find(apps, MEMORY_APP)
    if memory is None or memory.get("state") not in RUNNING or not memory.get("url"):
        return None
    if uri.casefold().startswith(f"hoard://{MEMORY_APP}/"):
        return None
    path = item_page_path(memory.get("family"))
    if not locator:
        path = _LOCATOR_PARAM.sub(lambda m: m.group(1) if m.group(2) else "", path).rstrip("?&")
    encoded_uri = quote(uri, safe="")
    encoded_locator = quote(locator, safe="")
    filled = path.replace("{uri}", encoded_uri).replace("{locator}", encoded_locator)
    if _has_parent_segment(filled):
        filled = "/item?uri=" + encoded_uri + ("&locator=" + encoded_locator if locator else "")
    return {"url": join(str(memory["url"]), filled), "app": str(memory.get("id") or MEMORY_APP),
            "app_name": str(memory.get("name") or memory.get("id") or MEMORY_APP), "state": str(memory.get("state"))}


def _host_of(family: Any) -> Optional[tuple[str, str]]:
    """``(host id, module)`` of an app hosted inside another and not standalone; None otherwise."""
    if not isinstance(family, dict) or not isinstance(family.get("absorbed_by"), dict):
        return None
    absorbed = family["absorbed_by"]
    host = absorbed.get("id")
    if not isinstance(host, str) or not host.strip():
        return None
    if absorbed.get("standalone", family.get("standalone")) is True:
        return None
    module = absorbed.get("module")
    module = module.strip().strip("/") if isinstance(module, str) else ""
    if module and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,40}(?:/[A-Za-z0-9][A-Za-z0-9_-]{0,40}){0,3}", module):
        module = ""
    return host.strip(), module


# ---- resolving ---------------------------------------------------------------------------------------------------------

def _find(apps: dict[str, dict[str, Any]], app_id: str) -> Optional[dict[str, Any]]:
    if app_id in apps:
        return apps[app_id]
    folded = app_id.casefold()
    return next((a for k, a in apps.items() if k.casefold() == folded), None)


def _uri_owner(apps: dict[str, dict[str, Any]], app_id: str) -> Optional[dict[str, Any]]:
    direct = _find(apps, app_id)
    if direct is not None:
        return direct
    matches, hosts = [], []
    for app in apps.values():
        family = app.get("family")
        if not isinstance(family, dict):
            continue
        hosted = _host_of(family)
        aliases = family.get("aliases")
        absorbed = family.get("absorbs")
        if (hosted and hosted[1] == app_id) or (isinstance(aliases, list) and app_id in aliases):
            matches.append(app)
        if isinstance(absorbed, list) and any(isinstance(name, str) and name.removesuffix("_hoard") == app_id
                                              for name in absorbed):
            hosts.append(app)
    matches = matches or hosts
    return matches[0] if len(matches) == 1 else None


def resolve(uri: Any, locator: Any = None, apps: Iterable[dict[str, Any]] = (), *,
            memory_hit: bool = False) -> dict[str, Any]:
    """Where ``uri`` (and the passage ``locator``) opens.

    ``apps``: ``[{id, name, url, state, launchable, family}]`` (the Hub's snapshot entries). Answer::

        {ok, uri, locator, uri_app, app, app_name, state, launchable, action, url, exact, pattern?,
         locator_used, hosted_in?, module?, reason, note: {es, en}, memory_page?: {url, app, app_name, state}}

    ``app`` is the app whose window opens (the host for a hosted app). ``exact`` is true when a declared pattern
    matched or a known memory item has no registered owner (``memory_hit``). ``action`` is ``open`` (running),
    ``start`` (stopped and startable: start it, then open) or
    ``unavailable``. ``reason``: ``pattern``, ``no_pattern`` (the app declares none: its home opens) or ``no_match``
    (none of its patterns fits this URI: its home opens). ``memory_page`` is there when the place is not exact and the
    central memory runs: its page for the item, an alternative to the app's home (:func:`memory_page`). Errors: ``{ok: false, status, code, error}`` with ``code``
    ``bad_uri`` (400) or ``unknown_app`` (404)."""
    try:
        uri_app, body, fragment = parse_uri(uri)
    except ValueError as exc:
        return {"ok": False, "status": 400, "code": "bad_uri", "error": str(exc)}
    uri_text = str(uri).strip()
    loc = str(locator).strip() if isinstance(locator, (str, int)) and str(locator).strip() else fragment
    if len(loc) > MAX_LOCATOR:
        return {"ok": False, "status": 400, "code": "bad_uri", "error": "locator is too long"}
    by_id = {str(a.get("id")): a for a in apps if isinstance(a, dict) and a.get("id")}
    guest = _uri_owner(by_id, uri_app)
    if guest is None:
        page = memory_page(f"hoard://{body}", loc, by_id) if memory_hit else None
        if page:
            return {**page, "ok": True, "uri": uri_text, "uri_app": uri_app, "locator": loc,
                    "action": "open", "launchable": False, "exact": True, "locator_used": bool(loc),
                    "reason": "memory_page", "memory_page": page,
                    "note": _note("Abre la ficha del elemento en la memoria.", "Opens the item's memory page.")}
        return {"ok": False, "status": 404, "code": "unknown_app", "uri_app": uri_app, "uri": uri_text,
                "error": f"no app of the family is called {uri_app}",
                "note": _note(f"Ninguna aplicación del Hub se llama «{uri_app}».",
                              f"No application on the Hub is called “{uri_app}”.")}
    owner, base, module = guest, str(guest.get("url") or ""), ""
    own, _ = declared_patterns(guest.get("family"))
    namespaces = {uri_app, str(guest["id"]).casefold()}
    host_patterns = []
    hosted = _host_of(guest.get("family"))
    if hosted is not None:
        host = _find(by_id, hosted[0])
        if host is not None:
            owner, module = host, hosted[1]
            host_base = str(host.get("url") or "")
            base = join(host_base, "/" + module) if module else host_base
            host_patterns, _ = declared_patterns(host.get("family"))
    candidates = [(p, base) for p in own if p.app in namespaces]
    if host_patterns:
        candidates.extend((p, host_base) for p in host_patterns if p.app in namespaces)
        # A guest may also use its host's own patterns under that module's mount.
        if module:
            candidates.extend((p, host_base) for p in host_patterns if p.app == owner["id"]
                              and (urlsplit(p.path).path + "/").startswith(f"/{module}/"))

    out: dict[str, Any] = {"ok": True, "uri": uri_text, "locator": loc, "uri_app": str(guest.get("id")),
                           "app": str(owner.get("id")), "app_name": str(owner.get("name") or owner.get("id")),
                           "state": str(owner.get("state") or "down"), "launchable": bool(owner.get("launchable")),
                           "exact": False, "locator_used": False}
    if owner is not guest:
        out.update(hosted_in=out["app"], module=module, guest_name=str(guest.get("name") or guest.get("id")))
    chosen = None
    suffix = body.split("/", 1)[1]
    for pattern, pattern_base in candidates:
        if pattern.needs_locator and not loc:
            continue
        match_body = pattern.app + "/" + suffix
        values = pattern.match(match_body, loc)
        if values is not None:
            path = pattern.fill(values, uri=f"hoard://{body}", locator=loc)
            if not _has_parent_segment(path):
                chosen = (pattern, join(pattern_base, path))
                break
    name = out["app_name"]
    if chosen is not None:
        pattern, url = chosen
        out.update(url=url, exact=True,
                   pattern=pattern.to_dict(), locator_used=pattern.needs_locator, reason="pattern",
                   note=_note(f"Abre el elemento en {name}.", f"Opens the item in {name}."))
        if loc and not pattern.needs_locator:
            out["note"] = _note(f"Abre el documento en {name}; la aplicación no sabe ir al pasaje.",
                                f"Opens the document in {name}; the application cannot go to the passage.")
    else:
        home_path = str(guest.get("home") or "/") if owner is guest else "/"
        home = join(base, home_path) if base else ""
        out.update(url=home, reason="no_match" if candidates else "no_pattern",
                   note=_note(f"{name} no sabe abrir este elemento directamente: se abre su portada.",
                              f"{name} cannot open this item directly: its home page opens."))
    if owner is not guest and guest.get("hosted_off"):
        # The host runs but the module that holds this item is switched off: open the host, where it is switched on,
        # instead of a module page that only answers "module is off".
        guest_name = out["guest_name"]
        host_url = str(owner.get("url") or "")
        out.pop("pattern", None)
        out.update(url=join(host_url, "/") if host_url else "", exact=False, locator_used=False, reason="module_off",
                   module_off=True,
                   note=_note(f"El módulo {guest_name} está apagado en {name}: se abre {name} para activarlo.",
                              f"The {guest_name} module is off in {name}: {name} opens so it can be switched on."))
    state = out["state"]
    if state in RUNNING or state == "starting":
        out["action"] = "open"
    elif out["launchable"]:
        out["action"] = "start"
    else:
        out["action"] = "unavailable"
        out["note"] = _note(f"{name} está parada y el Hub no puede arrancarla.",
                            f"{name} is stopped and the Hub cannot start it.")
    if not out["url"]:
        out["action"] = "unavailable"
    if not out["exact"] and out.get("reason") in FALLBACK_REASONS:
        page = memory_page(f"hoard://{body}", loc, by_id)
        if page is not None:
            out["memory_page"] = page
            if guest.get("prefer_memory_page"):
                # A space whose items only exist in the memory: its page is the item's exact place.
                return {**page, "ok": True, "uri": uri_text, "uri_app": out["uri_app"], "locator": loc,
                        "action": "open", "launchable": False, "exact": True, "locator_used": bool(loc),
                        "reason": "memory_page", "memory_page": page, "space": out["uri_app"],
                        "note": _note("Abre la ficha del elemento en la memoria.", "Opens the item's memory page.")}
    return out


MAX_SELECTION = 50


def _selection_uris(selection: Any) -> list[str]:
    """The URIs of a selection: ``[uri]`` or ``[{uri, locator?, revision?}]`` (a single item is accepted too)."""
    items = selection if isinstance(selection, list) else [selection]
    out = []
    for item in items[:MAX_SELECTION]:
        uri = item.get("uri") if isinstance(item, dict) else item
        if isinstance(uri, str) and URI_RE.match(uri.strip()):
            out.append(uri.strip().partition("#")[0])
    return list(dict.fromkeys(out))


def handoff_selection(args: Any) -> Any:
    """The selection of a ``hub_handoff_actions`` call: ``selection``, or ``uris`` (the obvious spelling), or both
    merged. One string is a list of one; a string holding a JSON list (a client that encoded it twice) is read."""
    if not isinstance(args, dict):
        return args
    picked: list[Any] = []
    for key in ("selection", "uris"):
        value = args.get(key)
        if isinstance(value, str) and value.strip().startswith("["):
            try:
                value = json.loads(value)
            except ValueError:
                pass
        if value is None:
            continue
        picked.extend(value if isinstance(value, list) else [value])
    return picked


def _accepts(token: str, uri_app: str, kind: str) -> bool:
    """Whether a receiver's ``accepts`` entry (``app/kind`` or a bare ``kind``) takes ``hoard://uri_app/kind/...``."""
    token = token.strip().casefold()
    if "/" in token:
        app, _, want = token.partition("/")
        return app == uri_app and want == kind
    return token == kind


def handoff_actions(selection: Any, apps: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """Which apps can take the selected items, from their ``x-family.handoffs`` declarations
    (``{v, tool, accepts: [app/kind | kind], result_kind}``)::

        {ok, selection: [uri], actions: [{app, app_name, state, tool, v, accepts, result_kind, items: [uri],
                                          hosted_in?}]}

    One action per receiver tool, with the selected items it accepts; running receivers first. Pure: it reads the
    apps as plain dicts (the Hub's snapshot entries)."""
    uris = _selection_uris(selection)
    if not uris:
        return {"ok": False, "status": 400, "code": "bad_selection",
                "error": "selection (or uris) must hold at least one hoard://<app>/<type>/<id> URI, "
                         "e.g. {\"uris\": [\"hoard://links/link/1\"]}"}
    parsed = []
    for uri in uris:
        app, body, _ = parse_uri(uri)
        kind = body.split("/", 2)[1].casefold() if body.count("/") >= 1 else ""
        parsed.append((uri, app.casefold(), kind))
    by_id = {str(a.get("id")): a for a in apps if isinstance(a, dict) and a.get("id")}
    actions = []
    for app_id, app in sorted(by_id.items()):
        family = app.get("family")
        rows = family.get("handoffs") if isinstance(family, dict) else None
        if not isinstance(rows, list):
            continue
        for row in rows:
            if not isinstance(row, dict) or not isinstance(row.get("tool"), str) or not isinstance(row.get("accepts"), list):
                continue
            accepts = [t for t in row["accepts"] if isinstance(t, str) and t.strip()]
            items = [uri for uri, src, kind in parsed if any(_accepts(t, src, kind) for t in accepts)]
            if not items:
                continue
            action = {"app": app_id, "app_name": str(app.get("name") or app_id), "state": str(app.get("state") or "down"),
                      "tool": row["tool"], "v": row.get("v", 1), "accepts": accepts,
                      "result_kind": str(row.get("result_kind") or ""), "items": items}
            hosted = _host_of(family)
            if hosted is not None:
                action["hosted_in"] = hosted[0]
            actions.append(action)
    actions.sort(key=lambda a: (a["state"] not in RUNNING, a["app"], a["tool"]))
    return {"ok": True, "selection": uris, "actions": actions}


def check_manifest(family: Any) -> dict[str, Any]:
    """What an app's ``x-family.open`` declares: ``{patterns: [{uri, path}], errors}`` (for docs and audits)."""
    patterns, errors = declared_patterns(family)
    return {"patterns": [p.to_dict() for p in patterns], "errors": errors}


# ---- the memory, resolved ----------------------------------------------------------------------------------------------

def _hit_date(raw: Any) -> str:
    if not isinstance(raw, dict):
        return ""
    for key in DATE_KEYS:
        if isinstance(raw.get(key), str) and raw[key].strip():
            return raw[key].strip()
    source = raw.get("source")
    if isinstance(source, dict):
        for key in ("added_at", *DATE_KEYS):
            if isinstance(source.get(key), str) and source[key].strip():
                return source[key].strip()
    return ""


def memory_hits(answer: Any, limit: int, passages: bool) -> list[dict[str, Any]]:
    """A ``mopple_recall`` answer as ``[{uri, title, snippet, app, kind, locator, date, score?}]``."""
    from .search import _unwrap, mopple_hits
    data = _unwrap(answer)
    raw_hits = data.get("hits") if isinstance(data, dict) and isinstance(data.get("hits"), list) else []
    dates = {str(h.get("uri") or ""): _hit_date(h) for h in raw_hits if isinstance(h, dict)}
    out = []
    for h in mopple_hits(data, limit, passages=passages):
        uri = h.get("ref") or ""
        if not uri:
            continue
        hit = {"uri": uri, "title": h["title"], "snippet": h["snippet"], "app": h["app"], "kind": h.get("kind") or "",
               "locator": h.get("locator") or "", "date": dates.get(uri, "")}
        for key in ("score", "dates", "matched_terms", "matched_words"):
            if key in h:
                hit[key] = h[key]
        out.append(hit)
    return out


# ---- the facet ---------------------------------------------------------------------------------------------------------

class OpenUriFacet(Facet):
    id = "open_uri"
    ui_scripts = ("words.js", "open_uri.js")

    def __init__(self, hub: Any):
        super().__init__(hub)
        self.memory_timeout_s = MEMORY_TIMEOUT_S
        self.describe_timeout_s = DESCRIBE_TIMEOUT_S
        self._describe_lock = threading.Lock()
        self._describe_cache: dict[str, tuple[float, dict[str, Any]]] = {}
        self._describe_slots = threading.BoundedSemaphore(DESCRIBE_MAX_INFLIGHT)

    def manifests_changed(self, app_ids: list[str]) -> None:
        """A manifest was read again (an app's name, the memory's item page): describe anew."""
        with self._describe_lock:
            self._describe_cache.clear()

    def _apps(self) -> list[dict[str, Any]]:
        try:
            snap = self.hub.snapshot() or {}
        except Exception:  # noqa: BLE001
            snap = {}
        apps = [a for a in snap.get("apps") or [] if isinstance(a, dict)]
        if not apps:
            apps = [{**a.to_dict(check_icon=False), "state": "down"} for a in getattr(self.hub, "apps", [])]
        if not any(str(a.get("id") or "").casefold() == FAUSTUS_APP for a in apps):
            # Faustus has no manifest: the snapshot's Faustus status says where it runs (here or on a Spark).
            entry = faustus_entry(snap.get("faustus"))
            if entry is not None:
                apps.append(entry)
        # The Hub's own spaces (Ágora, the agents' knowledge) own their addresses too.
        hub_url = getattr(getattr(self.hub, "config", None), "url", "")
        apps.extend(space_entries(hub_url, (str(a.get("id") or "") for a in apps)))
        return apps

    def resolve(self, uri: Any, locator: Any = None, *, lookup_memory: bool = True) -> dict[str, Any]:
        text = str(uri or "").strip()
        m = URI_RE.match(text)
        if m and self.hub.get(m.group(1)) is not None and self.hub.get(m.group(1)).id != m.group(1):
            text = f"hoard://{self.hub.get(m.group(1)).id}/" + text.split("/", 3)[3]     # a renamed app's old id
        apps = self._apps()
        res = resolve(text, locator, apps)
        if lookup_memory and res.get("code") == "unknown_app" and self.describe(text).get("known"):
            return resolve(text, locator, apps, memory_hit=True)
        if res.get("ok") and res.get("reason") in ("no_pattern", "no_match"):
            # The pattern may have been declared since the manifest was read: compare it with the disk and try again.
            check = getattr(self.hub, "check_manifests", None)
            ids = [i for i in dict.fromkeys((res.get("uri_app"), res.get("app"))) if i]
            if callable(check) and check(ids, reason=res["reason"]):
                res = resolve(text, locator, self._apps())
        if any(a.get("hub_space") and a["id"] == res.get("uri_app") for a in apps):
            res = self._in_space(res, text, apps, lookup_memory)
        if not lookup_memory:
            res.pop("memory_page", None)
        return res

    def _in_space(self, res: dict[str, Any], text: str, apps: list[dict[str, Any]], lookup_memory: bool) -> dict[str, Any]:
        """An address of the Hub's own spaces, checked against what there is: a thread or a task of the Ágora opens at
        its conversation, in its own space; one that does not exist, or a note the memory does not have, is
        ``404 not_found`` instead of an empty page. A memory that does not answer is not a missing item."""
        plain = text.partition("#")[0]
        item = AGORA_ITEM.match(plain)
        agora = getattr(getattr(self.hub, "_facets_by_id", {}).get("agora"), "agora", None)
        if item and agora is not None:
            found = agora.locate(item.group(1).lower(), item.group(2))
            if found is None or not found.get("thread_id"):
                return missing_item(text)
            place = resolve(f"hoard://agora/thread/{found['thread_id']}", res.get("locator") or None, apps)
            from .agora import DEFAULT_SPACE_ID
            if found.get("space_id") and found["space_id"] != DEFAULT_SPACE_ID and "/#agora-" in str(place.get("url")):
                place["url"] = place["url"].replace("/#agora-", f"/?space_id={quote(str(found['space_id']), safe='')}#agora-")
            return {**place, "uri": res.get("uri") or text}
        if lookup_memory and res.get("reason") == "memory_page" and self.describe(plain).get("reason") == "not_found":
            return missing_item(text)
        return res

    def _show(self, url: str, app_id: str, name: str, mode: str) -> dict[str, Any]:
        cfg = self.hub.config
        if mode == "browser":
            return open_in_browser(url)
        app = self.hub.get(app_id)
        size = getattr(cfg, "window_size", (1280, 860))
        home = next((str(a.get("url") or "") for a in self._apps() if a.get("id") == app_id), "")
        return open_window(url, app_id, cfg.profiles_dir, browser=cfg.browser, size=(int(size[0]), int(size[1])),
                           engine=cfg.window_engine, name=getattr(app, "name", name), home=home,
                           icon=getattr(app, "icon_path", None))

    def _elsewhere(self) -> bool:
        """Whoever asks is not at this machine (the Hub is on a trip, or it is the phone): the page that asked goes to the address itself."""
        return FROM_DOOR.get() or bool(getattr(getattr(self.hub, "placement", None), "here", False))

    def show_small(self, url: str, app_id: str, own: dict[str, Any]) -> dict[str, Any]:
        """A page of an app in a small window beside its main one, with the same session: ``own`` is ``{window, name, size, icon, uri}``."""
        cfg = self.hub.config
        return open_window(url, app_id, cfg.profiles_dir, browser=cfg.browser, size=tuple(own["size"]), engine=cfg.window_engine,
                           name=own.get("name") or app_id, icon=own.get("icon"), window=own["window"], uri=own.get("uri") or "")

    def open_memory_page(self, res: dict[str, Any], mode: str = "window") -> dict[str, Any]:
        """Open the central memory's page for a resolved URI (``res["memory_page"]``) in the memory's own window.
        ``409 no_memory_page`` when the resolution offers none (an exact place, or the memory is not running)."""
        page = res.get("memory_page")
        if not isinstance(page, dict) or not page.get("url"):
            return {**res, "ok": False, "status": 409, "code": "no_memory_page", "target": "memory",
                    "error": "the central memory has no page to offer for this item now"}
        out = {**res, "target": "memory", "opened_url": page["url"], "opened_app": page["app"],
               "opened_app_name": page["app_name"]}
        if getattr(self.hub.config, "isolated", False):
            return {**out, "opened": False, "mode": "headless"}
        if mode == "page" or self._elsewhere():
            return {**out, "url": page["url"], "app": page["app"], "app_name": page["app_name"], "opened": False, "mode": "url"}
        shown = self._show(page["url"], page["app"], page["app_name"], mode)
        out.update(opened=bool(shown.get("ok")), mode=shown.get("mode") or mode)
        if not shown.get("ok"):
            out.update(ok=False, status=502, code="open_failed",
                       error=str(shown.get("error") or shown.get("detail") or "not opened"))
        return out

    def open(self, uri: Any, locator: Any = None, *, start: bool = False, mode: str = "window",
             target: str = "app") -> dict[str, Any]:
        """Open the resolved address in the app's own window (``mode: "browser"`` for a browser tab, ``"page"`` when
        the page that asks goes there itself, as on a phone: nothing is opened here). A stopped app is
        only started with ``start: true``; without it the answer is ``409 not_running`` with the resolution.
        ``target: "memory"`` opens the central memory's page for the item instead (:meth:`open_memory_page`); the
        owning app is neither started nor opened."""
        res = self.resolve(uri, locator)
        if not res.get("ok"):
            return res
        if target == "memory" or res.get("reason") == "memory_page":
            return self.open_memory_page(res, mode)
        if res["action"] == "unavailable" and res["app"] == FAUSTUS_APP and hasattr(self.hub, "_refresh_faustus"):
            self.hub._refresh_faustus()                                  # what was known of it may be from before it started
            self.hub.invalidate_snapshot()
            res = self.resolve(uri, locator)
        if res["action"] == "unavailable":
            return {**res, "ok": False, "status": 409, "code": "unavailable",
                    "error": f"{res['app']} is not running and cannot be started here"}
        started = None
        if res["action"] == "start":
            if not start:
                return {**res, "ok": False, "status": 409, "code": "not_running",
                        "error": f"{res['app']} is not running; send start: true to start it first"}
            started = self.hub.start(res["app"], wait=True)
            if not started.get("ok"):
                return {**res, "ok": False, "status": int(started.get("status") or 409), "code": "start_failed",
                        "error": str(started.get("error") or "the app did not start"), "started": started}
            res = {**res, "state": "running", "action": "open"}
        cfg = self.hub.config
        away, page = self._elsewhere(), mode == "page"
        app = self.hub.get(res["app"])
        if page and not away and app is not None and app.kind == "window-app":      # it has no page for a phone: the memory's, or nothing
            sheet = res.get("memory_page") or memory_page(res["uri"], res["locator"], {str(a["id"]): a for a in self._apps() if a.get("id")})
            if sheet:
                return self.open_memory_page({**res, "memory_page": sheet}, mode)
            return {**res, "ok": False, "status": 409, "code": "only_here", "url": "", "error": f"{app.name} only opens on its own computer",
                    "note": _note(f"{res['app_name']} solo se abre en su ordenador.", f"{res['app_name']} only opens on its own computer.")}
        if page and not away and getattr(self.hub.facet("travel") if hasattr(self.hub, "facet") else None, "phone", None) is not None:
            res = {**res, "url": self.hub.facet("travel").phone.address(res["url"])}       # asked by a page that is not behind the door of the PC
        if getattr(cfg, "isolated", False) or page and not away:
            return {**res, "opened": False, "mode": "page" if page else "headless", **({"started": started} if started else {})}
        route = open_route_of(app.family) if app else None
        if away:
            if route and app.kind == "window-app":     # it is seen through the door (travel_screen.py): its own window goes to the place
                shown = deliver_open(app, route, {"uri": res["uri"].partition("#")[0], "locator": res["locator"] or None}, res["state"])
                res = {**res, "url": app.url, "exact": bool(shown.get("ok")) and res["exact"] and bool(shown.get("exact"))}
            return {**res, "opened": False, "mode": "url", **({"started": started} if started else {})}
        if route:
            state = res["state"]
            remote = self.hub.placement.remote_app(app.id)
            if remote and remote.get("url"):
                app = replace(app, url=remote["url"])
                state = remote["state"]
            payload = {"uri": res["uri"].partition("#")[0], "locator": res["locator"] or None}
            shown = deliver_open(app, route, payload, state)
        else:
            minis = self.hub.facet("miniapps") if res["app"] == FAUSTUS_APP and mode == "window" and hasattr(self.hub, "facet") else None
            own = minis.window(res["uri"]) if minis is not None else None
            shown = self.show_small(res["url"], res["app"], own) if own else self._show(res["url"], res["app"], res["app_name"], mode)
        out = {**res, "opened": bool(shown.get("ok")), "mode": shown.get("mode") or mode}
        if route and shown["ok"]:
            out["exact"] = res["exact"] and shown["exact"]
            if res["exact"] and not out["exact"]:
                out["locator_used"] = False
                out["note"] = _note("La aplicación se ha abierto en su portada.", "The app opened its home page.")
        if started:
            out["started"] = started
        if not shown.get("ok"):
            out.update(ok=False, status=502, code="open_failed", error=str(shown.get("error") or shown.get("detail") or "not opened"))
        return out

    def recall(self, q: str, limit: int = 8, passages: bool = True) -> dict[str, Any]:
        """The central memory's hits for ``q``, each with where it opens. ``memory``: ``up``, ``down`` (not installed or
        not running: nothing asked) or ``error``."""
        t0 = time.monotonic()
        q = str(q or "").strip()
        if not q:
            return {"ok": False, "status": 400, "error": "q is required"}
        limit = max(1, min(int(limit or 8), 20))
        apps = self._apps()
        memory = next((a for a in apps if a.get("id") == MEMORY_APP), None)
        if memory is None or memory.get("state") not in RUNNING:
            return {"ok": True, "q": q, "memory": "down", "hits": [],
                    "reason": "not installed" if memory is None else "not running", "took_ms": 0}
        args: dict[str, Any] = {"query": q, "limit": limit, **RECALL_EXTRAS}
        if passages:
            args["granularity"] = "passage"
        from .search import _unwrap
        res = self.hub.call_app(MEMORY_APP, MEMORY_TOOL, args, caller="hub", timeout=self.memory_timeout_s)
        for _ in range(2):
            # An older memory refuses what it does not know: ask again without it (first the extras, then passages).
            inner = _unwrap(res.get("result")) if res.get("ok") else _unwrap(res.get("body") or res.get("detail"))
            failed = not res.get("ok") or (isinstance(inner, dict) and inner.get("ok") is False)
            low = (str(res.get("error") or "") + " " + str(inner.get("error") if isinstance(inner, dict) else "")).lower()
            refused = [name for name in (*RECALL_EXTRAS, "granularity") if name in args and name in low]
            if not failed or not refused:
                break
            for name in refused:
                args.pop(name)
            passages = passages and "granularity" in args
            res = self.hub.call_app(MEMORY_APP, MEMORY_TOOL, args, caller="hub", timeout=self.memory_timeout_s)
        took = int((time.monotonic() - t0) * 1000)
        if not res.get("ok"):
            return {"ok": True, "q": q, "memory": "error", "hits": [], "took_ms": took,
                    "error": str(res.get("error") or f"HTTP {res.get('status')}")[:200]}
        inner = _unwrap(res.get("result"))
        if isinstance(inner, dict) and inner.get("ok") is False:
            return {"ok": True, "q": q, "memory": "error", "hits": [], "took_ms": took,
                    "error": str(inner.get("error") or "failed")[:200]}
        hits = memory_hits(inner, limit, passages)
        for hit in hits:
            where = resolve(hit["uri"], hit["locator"] or None, apps, memory_hit=True)
            hit["open"] = {k: where.get(k) for k in ("ok", "url", "exact", "app", "app_name", "state", "action",
                                                     "locator_used", "hosted_in", "guest_name", "module", "reason", "note",
                                                     "memory_page") if k in where}
        out = {"ok": True, "q": q, "memory": "up", "passages": passages, "hits": hits, "took_ms": took}
        if isinstance(inner, dict):
            if isinstance(inner.get("total"), int) and not isinstance(inner.get("total"), bool):
                out["total"] = inner["total"]
            counts = (inner.get("facets") or {}).get("origin_app") if isinstance(inner.get("facets"), dict) else None
            if isinstance(counts, dict):
                names = {str(a.get("id")): str(a.get("name") or a.get("id")) for a in apps}
                out["apps"] = [{"app": str(a), "name": names.get(str(a), str(a)), "count": n}
                               for a, n in sorted(counts.items(), key=lambda kv: (-int(kv[1]), str(kv[0])))
                               if isinstance(n, int) and not isinstance(n, bool)]
        return out

    # -- what a URI names --------------------------------------------------------------------------------------------------
    def _card(self, uri: str) -> tuple[str, Optional[dict[str, Any]]]:
        """``(reason, card)`` from the memory's ``mopple_get``: ``("ok", card)``, ``("not_found", None)``, or
        ``("memory_unavailable" | "timeout" | "busy", None)``. One call by URI, within the deadline, never started."""
        memory = next((a for a in self._apps() if a.get("id") == MEMORY_APP), None)
        if memory is None or memory.get("state") not in RUNNING:
            return "memory_unavailable", None
        if not self._describe_slots.acquire(blocking=False):
            return "busy", None
        try:
            # Every scope: a copied link names the item, not the sphere or project it was filed under (an Ágora
            # decision lives in a work project; without this the memory answers "not found" and the link fails).
            res = self.hub.call_app(MEMORY_APP, CARD_TOOL, {"uris": [uri], "scope_mode": "all"}, caller="hub",
                                    timeout=self.describe_timeout_s)
            low = (str(res.get("error") or "") + " " + str(res.get("body") or res.get("detail") or "")).lower()
            if not res.get("ok") and "scope_mode" in low:              # an older memory: one exact scope only
                res = self.hub.call_app(MEMORY_APP, CARD_TOOL, {"uris": [uri]}, caller="hub",
                                        timeout=self.describe_timeout_s)
        finally:
            self._describe_slots.release()
        from .search import _unwrap
        inner = _unwrap(res.get("result")) if res.get("ok") else None
        if not res.get("ok") or not isinstance(inner, dict) or inner.get("ok") is False:
            low = str(res.get("error") or "").lower()
            return ("timeout" if "timed out" in low or "timeout" in low else "memory_unavailable"), None
        items = inner.get("items") if isinstance(inner.get("items"), list) else []
        card = next((i for i in items if isinstance(i, dict) and i.get("uri") == uri), None)
        return ("ok", card) if card is not None else ("not_found", None)

    def describe(self, uri: Any) -> dict[str, Any]:
        """What ``uri`` names, for a link's label: ``{ok, uri, app, kind, id, locator, title, app_name, known,
        reason}`` (the shape of ``fam_open.describe``). ``title`` comes from the central memory's short card
        (``mopple_get``, one call within :data:`DESCRIBE_TIMEOUT_S`), ``app_name`` from the Hub's own app list (a
        hosted app keeps its own name). ``known`` says whether the memory has the item; ``reason`` is None, or
        ``not_found``, ``timeout``, ``busy``, ``memory_unavailable``. Answers are kept per URI (found:
        :data:`DESCRIBE_CACHE_S`; anything else: :data:`DESCRIBE_FAIL_CACHE_S`). A URI that is not a family URI is
        ``400 bad_uri``."""
        try:
            app_id, body, fragment = parse_uri(uri)
        except ValueError as exc:
            return {"ok": False, "status": 400, "reason": "bad_uri", "error": str(exc)}
        kind, _, rest = body.split("/", 1)[1].partition("/")
        key = f"hoard://{body}"
        base = {"ok": True, "uri": key, "app": app_id, "kind": unquote(kind), "id": unquote(rest),
                "locator": fragment or None}
        now = time.monotonic()
        with self._describe_lock:
            saved = self._describe_cache.get(key)
            if saved and saved[0] > now:
                return {**base, **saved[1], "cached": True}
        reason, card = self._card(key)
        title = card.get("title") if card else None
        title = " ".join(title.split())[:MAX_TITLE] if isinstance(title, str) else ""
        owner = self.hub.get(app_id)
        found = {"title": title or None, "app_name": getattr(owner, "name", None), "known": reason == "ok",
                 "reason": None if reason == "ok" else reason}
        if card and isinstance(card.get("kind"), str) and card["kind"].strip():
            found["item_kind"] = card["kind"].strip()[:64]
        if reason != "busy":
            with self._describe_lock:
                if len(self._describe_cache) >= DESCRIBE_CACHE_SIZE:
                    self._describe_cache.pop(next(iter(self._describe_cache)))
                self._describe_cache[key] = (now + (DESCRIBE_CACHE_S if reason == "ok" else DESCRIBE_FAIL_CACHE_S), found)
        return {**base, **found}

    # -- HTTP / tools ------------------------------------------------------------------------------------------------------
    def get(self, req: Request) -> Optional[Any]:
        if req.path in OPEN_PATHS:
            # Routing information comes from the same directory as /api/apps.
            # Only identified callers can look up an item that has no registered owner.
            return self.resolve(req.q("uri") or "", req.q("locator"), lookup_memory=req.caller() is not None)
        if req.path == "/api/open/recall":
            return deny_anonymous(req) or self.recall(req.q("q") or "", req.q_int("limit", 8),
                                                      passages=req.q_bool("passages", True))
        if req.path in DESCRIBE_PATHS:
            return deny_anonymous(req) or self.describe(req.q("uri") or "")
        if req.path == SCRIPT_PATH:
            # The script holds no data: it is the same text every app serves at this address.
            from ..uri_links_element import URI_LINKS_JS
            return Reply(body=URI_LINKS_JS.encode("utf-8"), content_type="application/javascript; charset=utf-8")
        return None

    def post(self, req: Request) -> Optional[Any]:
        if req.path not in OPEN_PATHS:
            return None
        if req.caller() is None:
            return {"ok": False, "status": 401, "error": "use the hub's page or send the hub's bearer token"}
        body = req.body or {}
        mode = body["mode"] if body.get("mode") in ("browser", "page") else "window"
        res = self.open(body.get("uri"), body.get("locator"), start=body.get("start") is True, mode=mode,
                        target="memory" if body.get("target") == "memory" else "app")
        if res.get("ok"):
            home = getattr(self.hub, "_facets_by_id", {}).get("today_home")   # «Hoy»: seguir donde lo dejaste
            if home is not None:
                home.record_open(res.get("uri"), body.get("title"), res.get("app"), body.get("origin"),
                                 locator=res.get("locator"))
        if res.get("ok") or res.get("code") == "open_failed":                         # without a window, the page follows the address
            arrivals = getattr(self.hub, "_facets_by_id", {}).get("arrivals")           # and this is the way back
            if arrivals is not None:
                arrivals.record(res, body.get("origin"), req.caller(), body.get("title"))
        return res

    @classmethod
    def tools(cls) -> list[dict[str, Any]]:
        return [{
            "name": "hub_open_uri",
            "description": "Where a family URI opens. Keywords: abrir por URI, enlace profundo, open uri, deep link, "
                           "hoard://.\nGiven hoard://<app>/<type>/<id> (and a passage locator from hub_search passages), "
                           "returns the address inside the owning app (url), whether it is the exact item (exact) or "
                           "only the app's home, the app's state and what must happen first (action: open, start, "
                           "unavailable). Read only: it opens nothing.",
            "inputSchema": {"type": "object", "properties": {
                "uri": {"type": "string", "description": "A hoard://<app>/<type>/<id> URI."},
                "locator": {"type": "string", "description": "The passage locator, when the hit is a passage."}},
                "required": ["uri"], "additionalProperties": False},
            "annotations": {"readOnlyHint": True},
        }, {
            "name": "hub_describe_uri",
            "description": "What a family URI names. Keywords: título de un elemento, qué es este enlace, describe uri, "
                           "hoard://.\nGiven hoard://<app>/<type>/<id>, returns the item's title from the central "
                           "memory (title, known), the app it belongs to (app, app_name), its type and id. Without "
                           "the memory it still names the app and the type (known: false, reason). Read only.",
            "inputSchema": {"type": "object", "properties": {
                "uri": {"type": "string", "description": "A hoard://<app>/<type>/<id> URI."}},
                "required": ["uri"], "additionalProperties": False},
            "annotations": {"readOnlyHint": True},
        }, {
            "name": "hub_handoff_actions",
            "description": "Which apps can take the selected items. Keywords: enviar a, mandar a otra app, destinos, "
                           "handoff, send to.\nGiven the selected items as hoard:// URIs (or {uri, locator, revision} "
                           "refs), returns the receiving tools the apps declare in x-family.handoffs that accept them: "
                           "{app, tool, v, accepts, result_kind, items, state}. With check: true each receiver's live "
                           "catalogue is read too (available, input_schema). Read only: it sends nothing; the action "
                           "itself runs with hub_call_app.\nExamples: {\"selection\": [\"hoard://links/link/1\"]}, "
                           "{\"uris\": [\"hoard://people/reminder/7\", \"hoard://dantzig/plan/3\"], \"check\": true}, "
                           "{\"selection\": [{\"uri\": \"hoard://kafka/document/9\", \"locator\": \"page:2\"}]}. "
                           "selection and uris are the same list (one string is taken as a list of one).",
            "inputSchema": {"type": "object", "properties": {
                "selection": {"description": "The items: hoard:// URIs or {uri, locator?, revision?} objects. "
                                             "Example: [\"hoard://links/link/1\"].",
                              "anyOf": [{"type": "array", "items": {"anyOf": [{"type": "string"}, {"type": "object"}]}},
                                        {"type": "string"}, {"type": "object"}]},
                "uris": {"description": "The same as selection, as a plain list of hoard:// URIs.",
                         "anyOf": [{"type": "array", "items": {"type": "string"}}, {"type": "string"}]},
                "check": {"type": "boolean", "description": "Also read each receiver's tool catalogue (slower)."}},
                "additionalProperties": False},
            "annotations": {"readOnlyHint": True},
        }]

    def handoffs(self, selection: Any, *, check: bool = False) -> dict[str, Any]:
        """:func:`handoff_actions` over the Hub's apps; with ``check`` each receiver's catalogue says whether the tool
        is really there now (``available``) and its ``input_schema``."""
        res = handoff_actions(selection, self._apps())
        if not res.get("ok") or not check or not res["actions"]:
            return res
        from concurrent.futures import ThreadPoolExecutor
        apps = sorted({a["app"] for a in res["actions"] if a["state"] in RUNNING})

        def catalogue(app_id: str) -> tuple[str, dict[str, Any]]:
            try:
                return app_id, self.hub.app_tools(app_id)
            except Exception as exc:  # noqa: BLE001
                return app_id, {"ok": False, "error": str(exc)}
        with ThreadPoolExecutor(max_workers=max(1, min(8, len(apps)))) as pool:
            catalogues = dict(pool.map(catalogue, apps)) if apps else {}
        for action in res["actions"]:
            cat = catalogues.get(action["app"])
            if not cat or not cat.get("ok"):
                action["available"] = None
                continue
            spec = next((t for t in cat.get("tools") or [] if isinstance(t, dict) and t.get("name") == action["tool"]), None)
            action["available"] = spec is not None
            if spec is not None and isinstance(spec.get("inputSchema"), dict):
                action["input_schema"] = spec["inputSchema"]
        return res

    def handlers(self) -> dict[str, Any]:
        def hub_open_uri(a: dict[str, Any]) -> dict[str, Any]:
            res = self.resolve(a.get("uri"), a.get("locator"))
            res.pop("status", None)
            return res

        def hub_describe_uri(a: dict[str, Any]) -> dict[str, Any]:
            res = self.describe(a.get("uri"))
            res.pop("status", None)
            return res

        def hub_handoff_actions(a: dict[str, Any]) -> dict[str, Any]:
            res = self.handoffs(handoff_selection(a), check=a.get("check") is True)
            res.pop("status", None)
            return res
        return {"hub_open_uri": hub_open_uri, "hub_describe_uri": hub_describe_uri,
                "hub_handoff_actions": hub_handoff_actions}


__all__ = ["OpenUriFacet", "Pattern", "check_manifest", "declared_patterns", "handoff_actions", "item_page_path",
           "join", "memory_hits",
           "memory_page", "parse_uri", "resolve"]
